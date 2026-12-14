//! 零拷贝、按需跳读的 Minecraft Chunk NBT 扫描器。
//!
//! 只提取地表渲染必需的最小字段：
//! - `DataVersion`（用于判定 1.16+ padded longs 还是旧版跨 long）
//! - `sections`（兼容 1.17 `Level.Sections`）中的 `Y`、`block_states.palette[].Name`、`block_states.data`
//!
//! 其他全部无关字段（`block_entities`、`structures`、`Heightmaps`、`biomes`、`SkyLight`、
//! `BlockLight`、`fluid_ticks`、`block_ticks`、`entities`、方块 `Properties` 等）均按二进制长度
//! 原地跳过，零堆分配、零树节点构造。

pub struct RawSection<'a> {
    pub sec_y: i32,
    pub palette: Vec<&'a str>,
    /// 指向原始大端 i64 字节切片（每个元素 8 字节），零拷贝引用解压缓冲。
    pub data_be_bytes: Option<&'a [u8]>,
}

pub struct ParsedChunk<'a> {
    pub padded_longs: bool,
    pub sections: Vec<RawSection<'a>>,
}

struct Cursor<'a> {
    buf: &'a [u8],
    pos: usize,
}

impl<'a> Cursor<'a> {
    #[inline]
    fn new(buf: &'a [u8]) -> Self {
        Self { buf, pos: 0 }
    }

    #[inline]
    fn read_u8(&mut self) -> Option<u8> {
        let b = *self.buf.get(self.pos)?;
        self.pos += 1;
        Some(b)
    }

    #[inline]
    fn read_i8(&mut self) -> Option<i8> {
        self.read_u8().map(|v| v as i8)
    }

    #[inline]
    fn read_u16(&mut self) -> Option<u16> {
        let slice = self.buf.get(self.pos..self.pos + 2)?;
        self.pos += 2;
        Some(u16::from_be_bytes([slice[0], slice[1]]))
    }

    #[inline]
    fn read_i32(&mut self) -> Option<i32> {
        let slice = self.buf.get(self.pos..self.pos + 4)?;
        self.pos += 4;
        Some(i32::from_be_bytes([slice[0], slice[1], slice[2], slice[3]]))
    }

    #[inline]
    fn skip(&mut self, n: usize) -> Option<()> {
        let next = self.pos.checked_add(n)?;
        if next > self.buf.len() {
            return None;
        }
        self.pos = next;
        Some(())
    }

    #[inline]
    fn read_slice(&mut self, n: usize) -> Option<&'a [u8]> {
        let next = self.pos.checked_add(n)?;
        if next > self.buf.len() {
            return None;
        }
        let s = &self.buf[self.pos..next];
        self.pos = next;
        Some(s)
    }

    #[inline]
    fn read_str(&mut self) -> Option<&'a str> {
        let len = self.read_u16()? as usize;
        let bytes = self.read_slice(len)?;
        std::str::from_utf8(bytes).ok()
    }

    /// 跳过任意 NBT payload（零堆分配）。
    fn skip_payload(&mut self, tag_type: u8, depth: u8) -> Option<()> {
        if depth > 64 {
            return None;
        }
        match tag_type {
            0 => Some(()),
            1 => self.skip(1),
            2 => self.skip(2),
            3 | 5 => self.skip(4),
            4 | 6 => self.skip(8),
            7 => {
                let len = self.read_i32()?;
                if len < 0 {
                    return None;
                }
                self.skip(len as usize)
            }
            8 => {
                let len = self.read_u16()? as usize;
                self.skip(len)
            }
            9 => {
                let elem_type = self.read_u8()?;
                let len = self.read_i32()?;
                if len <= 0 {
                    return Some(());
                }
                let count = len as usize;
                // 固定宽度基本类型直接乘法跳过，无需循环
                match elem_type {
                    0 => Some(()),
                    1 => self.skip(count),
                    2 => self.skip(count.checked_mul(2)?),
                    3 | 5 => self.skip(count.checked_mul(4)?),
                    4 | 6 => self.skip(count.checked_mul(8)?),
                    _ => {
                        for _ in 0..count {
                            self.skip_payload(elem_type, depth + 1)?;
                        }
                        Some(())
                    }
                }
            }
            10 => {
                loop {
                    let child_type = self.read_u8()?;
                    if child_type == 0 {
                        return Some(());
                    }
                    let name_len = self.read_u16()? as usize;
                    self.skip(name_len)?;
                    self.skip_payload(child_type, depth + 1)?;
                }
            }
            11 => {
                let len = self.read_i32()?;
                if len < 0 {
                    return None;
                }
                self.skip((len as usize).checked_mul(4)?)
            }
            12 => {
                let len = self.read_i32()?;
                if len < 0 {
                    return None;
                }
                self.skip((len as usize).checked_mul(8)?)
            }
            _ => None,
        }
    }

    fn parse_palette_list(&mut self) -> Option<Vec<&'a str>> {
        let elem_type = self.read_u8()?;
        let len = self.read_i32()?;
        if len <= 0 {
            return Some(Vec::new());
        }
        if elem_type != 10 {
            for _ in 0..len {
                self.skip_payload(elem_type, 1)?;
            }
            return Some(Vec::new());
        }
        let mut names = Vec::with_capacity(len as usize);
        for _ in 0..len {
            let mut block_name = "minecraft:air";
            loop {
                let child_type = self.read_u8()?;
                if child_type == 0 {
                    break;
                }
                let field = self.read_str()?;
                if child_type == 8 && field == "Name" {
                    block_name = self.read_str()?;
                } else {
                    self.skip_payload(child_type, 1)?;
                }
            }
            names.push(block_name);
        }
        Some(names)
    }

    fn parse_block_states(&mut self) -> Option<(Vec<&'a str>, Option<&'a [u8]>)> {
        let mut palette = Vec::new();
        let mut data_be: Option<&'a [u8]> = None;
        loop {
            let child_type = self.read_u8()?;
            if child_type == 0 {
                break;
            }
            let field = self.read_str()?;
            if child_type == 9 && field == "palette" {
                palette = self.parse_palette_list()?;
            } else if child_type == 12 && field == "data" {
                let count = self.read_i32()?;
                if count > 0 {
                    let byte_len = (count as usize).checked_mul(8)?;
                    data_be = Some(self.read_slice(byte_len)?);
                }
            } else {
                self.skip_payload(child_type, 1)?;
            }
        }
        Some((palette, data_be))
    }

    fn parse_sections_list(&mut self) -> Option<Vec<RawSection<'a>>> {
        let elem_type = self.read_u8()?;
        let len = self.read_i32()?;
        if len <= 0 {
            return Some(Vec::new());
        }
        if elem_type != 10 {
            for _ in 0..len {
                self.skip_payload(elem_type, 1)?;
            }
            return Some(Vec::new());
        }
        let mut sections = Vec::with_capacity(len as usize);
        for _ in 0..len {
            let mut sec_y: Option<i32> = None;
            let mut palette: Vec<&'a str> = Vec::new();
            let mut data_be: Option<&'a [u8]> = None;
            let mut has_new_block_states = false;

            loop {
                let child_type = self.read_u8()?;
                if child_type == 0 {
                    break;
                }
                let field = self.read_str()?;
                match (child_type, field) {
                    (1, "Y") => sec_y = Some(self.read_i8()? as i32),
                    (3, "Y") => sec_y = Some(self.read_i32()?),
                    (10, "block_states") => {
                        let (p, d) = self.parse_block_states()?;
                        palette = p;
                        data_be = d;
                        has_new_block_states = true;
                    }
                    (9, "Palette") if !has_new_block_states => {
                        palette = self.parse_palette_list()?;
                    }
                    (12, "BlockStates") if !has_new_block_states => {
                        let count = self.read_i32()?;
                        if count > 0 {
                            let byte_len = (count as usize).checked_mul(8)?;
                            data_be = Some(self.read_slice(byte_len)?);
                        }
                    }
                    _ => self.skip_payload(child_type, 1)?,
                }
            }

            if let Some(y) = sec_y {
                if !palette.is_empty() {
                    sections.push(RawSection {
                        sec_y: y,
                        palette,
                        data_be_bytes: data_be,
                    });
                }
            }
        }
        Some(sections)
    }

    fn parse_legacy_level(&mut self) -> Option<Vec<RawSection<'a>>> {
        let mut sections = Vec::new();
        loop {
            let child_type = self.read_u8()?;
            if child_type == 0 {
                break;
            }
            let field = self.read_str()?;
            if child_type == 9 && field == "Sections" {
                sections = self.parse_sections_list()?;
            } else {
                self.skip_payload(child_type, 1)?;
            }
        }
        Some(sections)
    }
}

/// 零拷贝扫描解压后的 chunk NBT 字节，仅提取 DataVersion 与 sections。
pub fn parse_chunk_sections<'a>(
    raw_nbt: &'a [u8],
    is_air: impl Fn(&str) -> bool,
) -> Option<ParsedChunk<'a>> {
    let mut cur = Cursor::new(raw_nbt);
    let root_type = cur.read_u8()?;
    if root_type != 10 {
        return None;
    }
    let root_name_len = cur.read_u16()? as usize;
    cur.skip(root_name_len)?;

    let mut data_version: i32 = 3465;
    let mut sections: Vec<RawSection<'a>> = Vec::new();

    loop {
        let child_type = cur.read_u8()?;
        if child_type == 0 {
            break;
        }
        let field = cur.read_str()?;
        match (child_type, field) {
            (3, "DataVersion") => {
                data_version = cur.read_i32()?;
            }
            (9, "sections") => {
                sections = cur.parse_sections_list()?;
            }
            (10, "Level") if sections.is_empty() => {
                sections = cur.parse_legacy_level()?;
            }
            _ => cur.skip_payload(child_type, 0)?,
        }
    }

    // 过滤整层纯空气 section 并按 sec_y 降序排列
    sections.retain(|s| !(s.palette.len() == 1 && is_air(s.palette[0])));
    sections.sort_unstable_by(|a, b| b.sec_y.cmp(&a.sec_y));

    Some(ParsedChunk {
        padded_longs: data_version >= 2529,
        sections,
    })
}
