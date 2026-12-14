//! 在引擎内完成区块分组、贡献归属和逐区块版本清单。数据库事务由后端持有。

use rayon::prelude::*;
use serde::{Deserialize, Serialize};
use std::cmp::Reverse;
use std::collections::HashMap;
use std::io::Write;

type Tile = (i32, i32);
// false 优先于 true，未渲染的瓦片按首次点亮时间排在已渲染瓦片前面。
type Priority = (bool, i64);

#[derive(Deserialize)]
pub struct Request {
    #[serde(default)]
    pub workers: usize,
    force: bool,
    rows: Vec<Chunk>,
}

// 与后端标量查询的列顺序一致。整型微秒避免浮点时间丢精度。
#[derive(Deserialize)]
struct Chunk {
    id: i64,
    cx: i32,
    cz: i32,
    revision: i64,
    first_lit_us: i64,
    last_contributed_us: i64,
    last_rendered_us: Option<i64>,
    first_account: Option<i64>,
    last_account: Option<i64>,
    dirty: bool,
}

impl Chunk {
    fn tile(&self) -> Tile {
        (self.cx >> 4, self.cz >> 4)
    }

    fn priority(&self) -> Priority {
        match self.last_rendered_us {
            Some(t) => (true, t),
            None => (false, self.first_lit_us),
        }
    }
}

#[derive(Serialize)]
struct TilePlan {
    tx: i32,
    ty: i32,
    cx: Vec<i32>,
    cz: Vec<i32>,
    chunk_ids: Vec<i64>,
    revisions: Vec<i64>,
    contributor: Option<i64>,
    source_us: i64,
    #[serde(skip)]
    priority: Priority,
}

impl TilePlan {
    fn group(&self) -> Tile {
        (self.tx >> 1, self.ty >> 1)
    }

    fn from_chunks(chunks: &[Chunk]) -> Result<Self, String> {
        // 分组由 par_chunk_by 产生，分组内按 id 升序排列。
        let (tx, ty) = chunks[0].tile();
        let latest = chunks
            .iter()
            .max_by_key(|c| (c.last_contributed_us, Reverse(c.id)))
            .unwrap();
        let mut occupied = [false; 256];
        let mut prev = None;
        for c in chunks {
            let i = ((c.cz & 15) * 16 + (c.cx & 15)) as usize;
            if occupied[i] || prev == Some(c.id) {
                return Err(format!("瓦片 ({tx}, {ty}) 含重复区块"));
            }
            occupied[i] = true;
            prev = Some(c.id);
        }
        Ok(Self {
            tx,
            ty,
            cx: chunks.iter().map(|c| c.cx).collect(),
            cz: chunks.iter().map(|c| c.cz).collect(),
            chunk_ids: chunks.iter().map(|c| c.id).collect(),
            revisions: chunks.iter().map(|c| c.revision).collect(),
            contributor: latest.last_account.or(latest.first_account),
            source_us: latest.last_contributed_us,
            priority: chunks.iter().map(Chunk::priority).min().unwrap(),
        })
    }
}

impl Request {
    fn plan(mut self) -> Result<Vec<TilePlan>, String> {
        // 在同一个 rayon 池中并行分组和归约。只要有一个区块脏，整张瓦片就要重绘。
        self.rows.par_sort_unstable_by_key(|c| (c.tile(), c.id));
        let mut tiles: Vec<TilePlan> = self
            .rows
            .par_chunk_by(|a, b| a.tile() == b.tile())
            .filter(|chunks| {
                self.force
                    || chunks
                        .iter()
                        .any(|c| c.dirty || c.last_rendered_us.is_none())
            })
            .map(TilePlan::from_chunks)
            .collect::<Result<_, _>>()?;

        // 同一父级瓦片的 2×2 子块一起排队，组首优先级取组内最早的一张。
        let mut groups = HashMap::<Tile, Priority>::new();
        for t in &tiles {
            groups
                .entry(t.group())
                .and_modify(|p| *p = (*p).min(t.priority))
                .or_insert(t.priority);
        }
        tiles.par_sort_unstable_by_key(|t| (groups[&t.group()], t.group(), t.priority, t.tx, t.ty));
        Ok(tiles)
    }

    pub fn write(self, mut out: impl Write) -> Result<(), String> {
        let count = self.rows.len();
        let tiles = self.plan()?;
        // 首行声明长度，避免子进程异常退出后将半份结果误当作完整清单。
        writeln!(out, r#"{{"rows":{},"tiles":{}}}"#, count, tiles.len())
            .map_err(|e| e.to_string())?;
        for tile in tiles {
            serde_json::to_writer(&mut out, &tile).map_err(|e| e.to_string())?;
            writeln!(out).map_err(|e| e.to_string())?;
        }
        out.flush().map_err(|e| e.to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn plan(rows: &str, force: bool, workers: usize) -> Result<Vec<TilePlan>, String> {
        let req: Request = serde_json::from_str(&format!(
            r#"{{"mode":"plan","rows":{rows},"force":{force}}}"#
        ))
        .unwrap();
        rayon::ThreadPoolBuilder::new()
            .num_threads(workers)
            .build()
            .unwrap()
            .install(|| req.plan())
    }

    #[test]
    fn priority_uses_group_then_tile_and_includes_clean_neighbours() {
        let rows = r#"[
            [8,-17,-1,11,20,80,55,2,6,true],
            [3,-32,-2,12,21,80,40,3,null,false],
            [6,-1,-1,7,33,70,null,4,8,false],
            [4,0,0,6,36,65,null,8,2,false],
            [5,32,10,8,19,25,20,9,3,true],
            [7,77,0,2,4,16,13,null,null,false]
        ]"#;
        let tiles = plan(rows, false, 4).unwrap();
        let coords = tiles.iter().map(|t| (t.tx, t.ty)).collect::<Vec<_>>();
        assert_eq!(coords, [(-1, -1), (-2, -1), (0, 0), (2, 0)]);
        let t = &tiles[1];
        assert_eq!(t.chunk_ids, [3, 8]);
        assert_eq!(t.revisions, [12, 11]);
        assert_eq!(t.priority, (true, 40));
        assert_eq!((t.contributor, t.source_us), (Some(3), 80));
        assert_eq!(plan(rows, true, 1).unwrap().len(), 5);
        assert_eq!(
            serde_json::to_string(&tiles).unwrap(),
            serde_json::to_string(&plan(rows, false, 1).unwrap()).unwrap()
        );
    }

    #[test]
    fn skips_clean_tiles_unless_forced_preserves_i64() {
        let rows = "[[9007199254740993,0,1,9007199254740994,1,9007199254740995,3,2,4,false]]";
        assert!(plan(rows, false, 2).unwrap().is_empty());
        let tile = plan(rows, true, 2).unwrap().pop().unwrap();
        assert_eq!(tile.chunk_ids, [9007199254740993]);
        assert_eq!(tile.revisions, [9007199254740994]);
        assert_eq!(tile.source_us, 9007199254740995);
        assert_eq!(tile.contributor, Some(4));
        assert!(plan("[]", true, 2).unwrap().is_empty());
    }

    #[test]
    fn repeated_chunk_rejected() {
        let rows = "[[1,0,0,1,0,1,2,1,2,true],[2,0,0,2,0,2,3,2,1,false]]";
        assert!(plan(rows, false, 2).is_err());
    }
}
