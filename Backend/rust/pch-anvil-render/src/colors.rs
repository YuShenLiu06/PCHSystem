//! Minecraft 2D 地表方块色表（与 Python `block_colors.py` 100% 像素对齐）。

use blake2::digest::consts::U3;
use blake2::{Blake2b, Digest};
use serde::Deserialize;
use std::collections::HashMap;
use std::fs;
use std::path::Path;

pub type Rgb = [u8; 3];

#[derive(Deserialize)]
struct ModColorCacheFile {
    #[serde(default)]
    colors: HashMap<String, [u8; 3]>,
}

pub struct ColorLookup {
    builtin: HashMap<&'static str, Rgb>,
    extra: HashMap<String, Rgb>,
}

impl ColorLookup {
    pub fn load(map_data_root: &str) -> Self {
        let mut extra = HashMap::new();
        if !map_data_root.trim().is_empty() {
            let cache_path = Path::new(map_data_root).join("block_colors.json");
            if let Ok(raw) = fs::read_to_string(cache_path) {
                if let Ok(parsed) = serde_json::from_str::<ModColorCacheFile>(&raw) {
                    for (k, v) in parsed.colors {
                        extra.insert(k.to_ascii_lowercase(), v);
                    }
                }
            }
        }
        Self {
            builtin: build_builtin_colors(),
            extra,
        }
    }

    #[inline]
    pub fn is_air(name: &str) -> bool {
        let key = strip_props_lower(name);
        matches!(
            key.as_ref(),
            "minecraft:air"
                | "minecraft:cave_air"
                | "minecraft:void_air"
                | "minecraft:barrier"
                | "minecraft:light"
                | "minecraft:structure_void"
        )
    }

    #[inline]
    pub fn is_water(name: &str) -> bool {
        let key = strip_props_lower(name);
        matches!(
            key.as_ref(),
            "minecraft:water"
                | "minecraft:bubble_column"
                | "minecraft:kelp"
                | "minecraft:kelp_plant"
                | "minecraft:seagrass"
                | "minecraft:tall_seagrass"
        )
    }

    pub fn get(&self, block_id: &str) -> Rgb {
        let key = strip_props_lower(block_id);
        let k = key.as_ref();
        if let Some(&c) = self.extra.get(k) {
            return c;
        }
        if let Some(&c) = self.builtin.get(k) {
            return c;
        }

        // 关键词兜底（顺序与 block_colors.py 完全一致）
        if k.contains("leaves") {
            return [62, 110, 44];
        }
        if k.contains("water") {
            return [48, 86, 178];
        }
        if k.contains("lava") {
            return [218, 92, 24];
        }
        if k.contains("sand") {
            return [212, 198, 152];
        }
        if k.contains("snow") {
            return [238, 245, 248];
        }
        if k.contains("ice") {
            return [140, 178, 238];
        }
        if k.contains("planks")
            || k.contains("log")
            || k.contains("wood")
            || k.contains("fence")
        {
            return [148, 116, 72];
        }
        if k.contains("deepslate") {
            return [78, 78, 84];
        }
        if k.contains("stone") || k.contains("brick") || k.contains("cobble") {
            return [124, 124, 126];
        }
        if k.contains("copper") {
            return [176, 104, 76];
        }
        if k.contains("brass") || k.contains("gold") {
            return [196, 160, 74];
        }
        if k.contains("iron") || k.contains("steel") || k.contains("zinc") {
            return [188, 192, 196];
        }
        if k.contains("glass") {
            return [182, 206, 214];
        }

        // 确定性 BLAKE2b(digest_size=3) 中性微调灰
        let mut hasher = Blake2b::<U3>::new();
        hasher.update(k.as_bytes());
        let d = hasher.finalize();
        let base = 122i16 + (d[0] % 24) as i16;
        let r = (base + (d[1] % 7) as i16 - 3) as u8;
        let g = (base + (d[2] % 7) as i16 - 3) as u8;
        [r, g, base as u8]
    }
}

#[inline]
fn strip_props_lower(raw: &str) -> std::borrow::Cow<'_, str> {
    let trimmed = raw.trim();
    let without_props = match trimmed.find('[') {
        Some(idx) => &trimmed[..idx],
        None => trimmed,
    };
    if without_props.bytes().any(|b| b.is_ascii_uppercase()) {
        std::borrow::Cow::Owned(without_props.to_ascii_lowercase())
    } else {
        std::borrow::Cow::Borrowed(without_props)
    }
}

fn build_builtin_colors() -> HashMap<&'static str, Rgb> {
    HashMap::from([
        // 自然地表
        ("minecraft:grass_block", [98, 152, 67]),
        ("minecraft:short_grass", [92, 146, 62]),
        ("minecraft:grass", [92, 146, 62]),
        ("minecraft:tall_grass", [88, 140, 58]),
        ("minecraft:fern", [84, 134, 58]),
        ("minecraft:dirt", [134, 96, 67]),
        ("minecraft:coarse_dirt", [122, 87, 60]),
        ("minecraft:podzol", [110, 82, 54]),
        ("minecraft:rooted_dirt", [138, 100, 72]),
        ("minecraft:mycelium", [111, 100, 106]),
        ("minecraft:mud", [62, 58, 63]),
        ("minecraft:clay", [158, 164, 176]),
        ("minecraft:moss_block", [92, 118, 46]),
        ("minecraft:moss_carpet", [98, 124, 50]),
        ("minecraft:farmland", [110, 72, 46]),
        ("minecraft:dirt_path", [156, 132, 84]),
        // 沙石与矿岩
        ("minecraft:sand", [219, 207, 163]),
        ("minecraft:red_sand", [190, 102, 33]),
        ("minecraft:sandstone", [214, 202, 156]),
        ("minecraft:red_sandstone", [184, 97, 30]),
        ("minecraft:gravel", [132, 128, 127]),
        ("minecraft:stone", [125, 125, 125]),
        ("minecraft:cobblestone", [116, 116, 116]),
        ("minecraft:mossy_cobblestone", [104, 118, 96]),
        ("minecraft:smooth_stone", [158, 158, 158]),
        ("minecraft:stone_bricks", [122, 122, 122]),
        ("minecraft:andesite", [134, 136, 136]),
        ("minecraft:diorite", [188, 188, 190]),
        ("minecraft:granite", [149, 103, 85]),
        ("minecraft:deepslate", [80, 80, 84]),
        ("minecraft:cobbled_deepslate", [76, 76, 82]),
        ("minecraft:tuff", [108, 109, 102]),
        ("minecraft:calcite", [222, 223, 218]),
        ("minecraft:dripstone_block", [134, 107, 92]),
        ("minecraft:bedrock", [56, 56, 56]),
        ("minecraft:obsidian", [26, 20, 38]),
        ("minecraft:crying_obsidian", [42, 22, 68]),
        // 冰雪
        ("minecraft:snow", [240, 246, 248]),
        ("minecraft:snow_block", [242, 248, 250]),
        ("minecraft:powder_snow", [236, 243, 246]),
        ("minecraft:ice", [146, 182, 242]),
        ("minecraft:packed_ice", [138, 174, 236]),
        ("minecraft:blue_ice", [116, 162, 242]),
        // 水与岩浆
        ("minecraft:water", [48, 86, 178]),
        ("minecraft:lava", [218, 92, 24]),
        // 树木与树叶
        ("minecraft:oak_leaves", [54, 104, 38]),
        ("minecraft:spruce_leaves", [48, 78, 52]),
        ("minecraft:birch_leaves", [86, 126, 58]),
        ("minecraft:jungle_leaves", [58, 118, 36]),
        ("minecraft:acacia_leaves", [84, 112, 42]),
        ("minecraft:dark_oak_leaves", [46, 84, 34]),
        ("minecraft:mangrove_leaves", [66, 98, 42]),
        ("minecraft:cherry_leaves", [228, 158, 182]),
        ("minecraft:azalea_leaves", [84, 118, 46]),
        ("minecraft:flowering_azalea_leaves", [118, 124, 68]),
        ("minecraft:oak_log", [112, 88, 56]),
        ("minecraft:spruce_log", [66, 48, 30]),
        ("minecraft:birch_log", [210, 208, 200]),
        ("minecraft:dark_oak_log", [62, 46, 28]),
        ("minecraft:oak_planks", [162, 130, 78]),
        ("minecraft:spruce_planks", [114, 84, 48]),
        ("minecraft:birch_planks", [192, 175, 121]),
        ("minecraft:dark_oak_planks", [66, 43, 20]),
        ("minecraft:cherry_planks", [224, 174, 170]),
        ("minecraft:bamboo_planks", [192, 172, 82]),
        ("minecraft:bamboo", [106, 146, 44]),
        ("minecraft:sugar_cane", [132, 176, 82]),
        ("minecraft:cactus", [82, 124, 48]),
        ("minecraft:lily_pad", [46, 112, 44]),
        // 农田与花卉
        ("minecraft:wheat", [182, 166, 62]),
        ("minecraft:carrots", [76, 132, 48]),
        ("minecraft:potatoes", [72, 128, 52]),
        ("minecraft:pumpkin", [196, 116, 28]),
        ("minecraft:melon", [114, 144, 38]),
        ("minecraft:dandelion", [232, 208, 48]),
        ("minecraft:poppy", [204, 52, 46]),
        // 建筑材料
        ("minecraft:bricks", [150, 96, 82]),
        ("minecraft:terracotta", [152, 94, 67]),
        ("minecraft:white_terracotta", [209, 178, 161]),
        ("minecraft:orange_terracotta", [161, 83, 37]),
        ("minecraft:yellow_terracotta", [186, 133, 35]),
        ("minecraft:red_terracotta", [143, 61, 46]),
        ("minecraft:brown_terracotta", [77, 51, 35]),
        ("minecraft:white_concrete", [207, 213, 214]),
        ("minecraft:gray_concrete", [55, 58, 62]),
        ("minecraft:light_gray_concrete", [125, 125, 115]),
        ("minecraft:black_concrete", [24, 26, 32]),
        ("minecraft:red_concrete", [142, 33, 33]),
        ("minecraft:blue_concrete", [44, 46, 143]),
        ("minecraft:green_concrete", [73, 91, 36]),
        ("minecraft:yellow_concrete", [240, 175, 21]),
        ("minecraft:iron_block", [214, 214, 214]),
        ("minecraft:gold_block", [244, 208, 66]),
        ("minecraft:diamond_block", [98, 224, 214]),
        ("minecraft:copper_block", [192, 107, 79]),
        ("minecraft:oxidized_copper", [82, 162, 132]),
        ("minecraft:redstone_block", [176, 34, 24]),
        ("minecraft:glass", [182, 206, 214]),
        ("minecraft:chest", [164, 118, 52]),
        ("minecraft:barrel", [134, 102, 64]),
        ("minecraft:crafting_table", [146, 104, 62]),
        ("minecraft:furnace", [110, 110, 110]),
        ("minecraft:rail", [132, 128, 118]),
        ("minecraft:powered_rail", [184, 146, 62]),
        ("minecraft:torch", [236, 198, 92]),
        ("minecraft:glowstone", [212, 176, 98]),
        ("minecraft:sea_lantern", [172, 214, 206]),
        ("minecraft:quartz_block", [234, 228, 220]),
        // 下界
        ("minecraft:netherrack", [106, 42, 42]),
        ("minecraft:nether_bricks", [48, 24, 30]),
        ("minecraft:soul_sand", [82, 62, 50]),
        ("minecraft:soul_soil", [74, 56, 46]),
        ("minecraft:basalt", [78, 78, 86]),
        ("minecraft:blackstone", [44, 40, 48]),
        ("minecraft:crimson_nylium", [134, 38, 46]),
        ("minecraft:warped_nylium", [42, 126, 118]),
        ("minecraft:crimson_wart_block", [120, 20, 26]),
        ("minecraft:warped_wart_block", [24, 118, 114]),
        ("minecraft:magma_block", [152, 64, 28]),
        ("minecraft:nether_quartz_ore", [134, 72, 68]),
        ("minecraft:nether_gold_ore", [142, 78, 44]),
        // 末地
        ("minecraft:end_stone", [218, 222, 158]),
        ("minecraft:end_stone_bricks", [214, 220, 152]),
        ("minecraft:purpur_block", [168, 120, 168]),
        ("minecraft:chorus_plant", [92, 60, 96]),
        // Create 机械动力常见方块
        ("create:andesite_casing", [132, 128, 118]),
        ("create:brass_casing", [182, 144, 74]),
        ("create:copper_casing", [176, 104, 74]),
        ("create:railway_casing", [68, 66, 74]),
        ("create:track", [92, 92, 98]),
        ("create:belt", [44, 44, 48]),
        ("create:cogwheel", [150, 118, 72]),
        ("create:large_cogwheel", [142, 110, 68]),
        ("create:shaft", [138, 142, 148]),
        ("create:mechanical_press", [118, 114, 108]),
        ("create:water_wheel", [124, 96, 62]),
        ("create:windmill_bearing", [164, 134, 84]),
        ("create:white_sail", [228, 224, 210]),
        ("create:depot", [126, 124, 120]),
        ("create:basin", [106, 106, 112]),
        ("create:fluid_pipe", [184, 112, 80]),
        ("create:fluid_tank", [174, 124, 88]),
    ])
}
