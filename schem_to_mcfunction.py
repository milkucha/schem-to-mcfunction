import sys
import math
import argparse
from pathlib import Path
from collections import Counter
import nbtlib

SCALE = 0.0625        # 1/16 — change to 0.125 for 1/8, etc.
VIEW_RANGE = 24.0
MAX_ENTITIES = 1000   # hard cap on block display entities per model
ROTATION_Y_DEG = 0    # clockwise rotation in degrees when viewed from above (0 = no rotation)

# Blocks that are not full opaque cubes — never merged and never used to cull neighbours.
_TRANSPARENT_KEYWORDS = (
    "slab", "stair", "fence", "wall", "gate", "door", "trapdoor",
    "glass", "bars", "air", "water", "lava", "fire", "torch",
    "lantern", "chain", "ladder", "vine", "carpet", "flower",
    "sapling", "mushroom", "crop", "wheat", "carrot", "potato",
    "sugar_cane", "bamboo", "coral", "sea_pickle", "sign", "banner",
    "skull", "head", "pot", "candle", "amethyst_cluster", "pointed_dripstone",
    "scaffolding", "snow_layer", "snow", "cobweb", "gravel",
)

# Maps block name (no namespace, no properties) -> canonical category representative.
# Blocks in the same category merge freely during the category / edge-preserving passes.
_BLOCK_CATEGORIES: dict[str, str] = {
    # Stone / brick family
    "stone":                            "minecraft:stone_bricks",
    "cracked_stone_bricks":             "minecraft:stone_bricks",
    "mossy_stone_bricks":               "minecraft:stone_bricks",
    "chiseled_stone_bricks":            "minecraft:stone_bricks",
    "smooth_stone":                     "minecraft:stone_bricks",
    "cobblestone":                      "minecraft:cobblestone",
    "mossy_cobblestone":                "minecraft:cobblestone",
    "polished_andesite":                "minecraft:andesite",
    "polished_diorite":                 "minecraft:diorite",
    "polished_granite":                 "minecraft:granite",
    # Sandstone
    "smooth_sandstone":                 "minecraft:sandstone",
    "cut_sandstone":                    "minecraft:sandstone",
    "chiseled_sandstone":               "minecraft:sandstone",
    "smooth_red_sandstone":             "minecraft:red_sandstone",
    "cut_red_sandstone":                "minecraft:red_sandstone",
    "chiseled_red_sandstone":           "minecraft:red_sandstone",
    # Deepslate
    "cobbled_deepslate":                "minecraft:deepslate_bricks",
    "polished_deepslate":               "minecraft:deepslate_bricks",
    "deepslate_tiles":                  "minecraft:deepslate_bricks",
    "cracked_deepslate_bricks":         "minecraft:deepslate_bricks",
    "cracked_deepslate_tiles":          "minecraft:deepslate_bricks",
    "chiseled_deepslate":               "minecraft:deepslate_bricks",
    # Quartz
    "quartz_pillar":                    "minecraft:quartz_block",
    "chiseled_quartz_block":            "minecraft:quartz_block",
    "smooth_quartz":                    "minecraft:quartz_block",
    # Nether brick
    "cracked_nether_bricks":            "minecraft:nether_bricks",
    "chiseled_nether_bricks":           "minecraft:nether_bricks",
    # Prismarine
    "prismarine_bricks":                "minecraft:prismarine",
    "dark_prismarine":                  "minecraft:prismarine",
    # Blackstone
    "polished_blackstone":              "minecraft:blackstone",
    "gilded_blackstone":                "minecraft:blackstone",
    "polished_blackstone_bricks":       "minecraft:blackstone",
    "cracked_polished_blackstone_bricks": "minecraft:blackstone",
    "chiseled_polished_blackstone":     "minecraft:blackstone",
    # End stone
    "end_stone_bricks":                 "minecraft:end_stone",
    # Wood — merge logs/wood into planks per species
    "oak_log":              "minecraft:oak_planks",
    "oak_wood":             "minecraft:oak_planks",
    "stripped_oak_log":     "minecraft:oak_planks",
    "stripped_oak_wood":    "minecraft:oak_planks",
    "spruce_log":           "minecraft:spruce_planks",
    "spruce_wood":          "minecraft:spruce_planks",
    "stripped_spruce_log":  "minecraft:spruce_planks",
    "stripped_spruce_wood": "minecraft:spruce_planks",
    "birch_log":            "minecraft:birch_planks",
    "birch_wood":           "minecraft:birch_planks",
    "stripped_birch_log":   "minecraft:birch_planks",
    "stripped_birch_wood":  "minecraft:birch_planks",
    "jungle_log":           "minecraft:jungle_planks",
    "jungle_wood":          "minecraft:jungle_planks",
    "stripped_jungle_log":  "minecraft:jungle_planks",
    "stripped_jungle_wood": "minecraft:jungle_planks",
    "acacia_log":           "minecraft:acacia_planks",
    "acacia_wood":          "minecraft:acacia_planks",
    "stripped_acacia_log":  "minecraft:acacia_planks",
    "stripped_acacia_wood": "minecraft:acacia_planks",
    "dark_oak_log":             "minecraft:dark_oak_planks",
    "dark_oak_wood":            "minecraft:dark_oak_planks",
    "stripped_dark_oak_log":    "minecraft:dark_oak_planks",
    "stripped_dark_oak_wood":   "minecraft:dark_oak_planks",
    # Concrete powder -> same-colour concrete
    "white_concrete_powder":        "minecraft:white_concrete",
    "orange_concrete_powder":       "minecraft:orange_concrete",
    "magenta_concrete_powder":      "minecraft:magenta_concrete",
    "light_blue_concrete_powder":   "minecraft:light_blue_concrete",
    "yellow_concrete_powder":       "minecraft:yellow_concrete",
    "lime_concrete_powder":         "minecraft:lime_concrete",
    "pink_concrete_powder":         "minecraft:pink_concrete",
    "gray_concrete_powder":         "minecraft:gray_concrete",
    "light_gray_concrete_powder":   "minecraft:light_gray_concrete",
    "cyan_concrete_powder":         "minecraft:cyan_concrete",
    "purple_concrete_powder":       "minecraft:purple_concrete",
    "blue_concrete_powder":         "minecraft:blue_concrete",
    "brown_concrete_powder":        "minecraft:brown_concrete",
    "green_concrete_powder":        "minecraft:green_concrete",
    "red_concrete_powder":          "minecraft:red_concrete",
    "black_concrete_powder":        "minecraft:black_concrete",
}


def categorize(state: str) -> str:
    name = state.split("[")[0].replace("minecraft:", "")
    return _BLOCK_CATEGORIES.get(name, state.split("[")[0])


def is_transparent(state: str) -> bool:
    name = state.split("[")[0].replace("minecraft:", "")
    return any(kw in name for kw in _TRANSPARENT_KEYWORDS)


def read_varints(data: bytes) -> list:
    values = []
    i = 0
    while i < len(data):
        value = 0
        shift = 0
        while True:
            byte = data[i] & 0xFF
            i += 1
            value |= (byte & 0x7F) << shift
            shift += 7
            if not (byte & 0x80):
                break
        values.append(value)
    return values


def parse_block_state_nbt(state: str) -> str:
    if "[" in state:
        name, props_str = state.split("[", 1)
        props_str = props_str.rstrip("]")
        props_nbt = ",".join(
            f'{k}:"{v}"' for pair in props_str.split(",") for k, v in [pair.split("=")]
        )
        return f'{{Name:"{name}",Properties:{{{props_nbt}}}}}'
    return f'{{Name:"{state}"}}'


def greedy_mesh(visible: dict, width: int, height: int, length: int) -> list:
    """Merge adjacent same-state full-cube blocks into axis-aligned boxes (X->Z->Y).
    Returns list of (x, y, z, w, h, d, state)."""
    used = set()
    boxes = []
    for y in range(height):
        for z in range(length):
            for x in range(width):
                if (x, y, z) in used:
                    continue
                state = visible.get((x, y, z))
                if state is None:
                    continue
                if is_transparent(state):
                    used.add((x, y, z))
                    boxes.append((x, y, z, 1, 1, 1, state))
                    continue
                w = 1
                while (x + w < width
                       and visible.get((x + w, y, z)) == state
                       and (x + w, y, z) not in used):
                    w += 1
                d = 1
                while z + d < length and all(
                    visible.get((x + dx, y, z + d)) == state
                    and (x + dx, y, z + d) not in used
                    for dx in range(w)
                ):
                    d += 1
                h = 1
                while y + h < height and all(
                    visible.get((x + dx, y + h, z + dz)) == state
                    and (x + dx, y + h, z + dz) not in used
                    for dx in range(w)
                    for dz in range(d)
                ):
                    h += 1
                for dy in range(h):
                    for dz in range(d):
                        for dx in range(w):
                            used.add((x + dx, y + dy, z + dz))
                boxes.append((x, y, z, w, h, d, state))
    return boxes


def voxel_downsample(visible: dict, voxel_size: int) -> tuple:
    """Collapse blocks into voxel_size^3 super-voxels, picking the most common state."""
    groups: dict = {}
    for (x, y, z), state in visible.items():
        key = (x // voxel_size, y // voxel_size, z // voxel_size)
        groups.setdefault(key, Counter())[state] += 1
    downsampled = {k: c.most_common(1)[0][0] for k, c in groups.items()}
    if downsampled:
        coords = list(downsampled.keys())
        vw = max(c[0] for c in coords) + 1
        vh = max(c[1] for c in coords) + 1
        vl = max(c[2] for c in coords) + 1
    else:
        vw = vh = vl = 0
    return downsampled, vw, vh, vl


def make_grouped_summon(box_scale_pairs: list, root_tag: str, part_tag: str, rotation_deg: float = 0) -> str:
    """Return a single /summon command: a root block_display with all block displays as passengers.
    box_scale_pairs is a list of ((x,y,z,w,h,d,state), effective_scale) tuples.
    rotation_deg rotates the whole miniature clockwise around the Y axis (viewed from above)."""

    # Resolve all translations/scales to world units first
    entities = []
    for (bx, by, bz, w, h, d, state), scale in box_scale_pairs:
        entities.append([
            round(bx * scale, 5),
            round(by * scale, 5),
            round(bz * scale, 5),
            round(w  * scale, 5),
            round(h  * scale, 5),
            round(d  * scale, 5),
            state,
        ])

    if rotation_deg % 360 != 0:
        theta = math.radians(rotation_deg)
        cos_t = math.cos(theta)
        sin_t = math.sin(theta)

        # Rotate around the XZ centre of the bounding box so the miniature spins in place
        all_tx = [e[0] for e in entities]
        all_tz = [e[2] for e in entities]
        cx = (min(all_tx) + max(all_tx)) / 2
        cz = (min(all_tz) + max(all_tz)) / 2

        # Quaternion [x,y,z,w] for clockwise Y rotation by theta degrees
        # CW from above = negative in right-hand rule around Y
        qy = round(-math.sin(math.radians(rotation_deg) / 2), 7)
        qw = round( math.cos(math.radians(rotation_deg) / 2), 7)
        left_rot = f"[0.0f,{qy}f,0.0f,{qw}f]"

        for e in entities:
            dx = e[0] - cx
            dz = e[2] - cz
            e[0] = round(cos_t * dx - sin_t * dz + cx, 5)
            e[2] = round(sin_t * dx + cos_t * dz + cz, 5)
    else:
        left_rot = "[0.0f,0.0f,0.0f,1.0f]"

    passengers = []
    for (tx, ty, tz, sx, sy, sz, state) in entities:
        bs = parse_block_state_nbt(state)
        passengers.append(
            f'{{id:"minecraft:block_display",Tags:["{part_tag}"],block_state:{bs},'
            f"transformation:{{translation:[{tx}f,{ty}f,{tz}f],left_rotation:{left_rot},"
            f"scale:[{sx}f,{sy}f,{sz}f],right_rotation:[0.0f,0.0f,0.0f,1.0f]}},"
            f"view_range:{VIEW_RANGE}f}}"
        )
    passengers_nbt = ",".join(passengers)
    return f'summon minecraft:block_display ~ ~ ~ {{Tags:["{root_tag}"],Passengers:[{passengers_nbt}]}}'


def convert(schem_path: Path, out_path: Path, rotation_deg: float = ROTATION_Y_DEG, max_entities: int = MAX_ENTITIES) -> None:
    nbt = nbtlib.load(str(schem_path))
    width  = int(nbt["Width"])
    height = int(nbt["Height"])
    length = int(nbt["Length"])

    palette: dict[int, str] = {int(v): k for k, v in nbt["Palette"].items()}
    raw    = bytes(b & 0xFF for b in nbt["BlockData"])
    blocks = read_varints(raw)
    total  = len(blocks)

    tag = out_path.stem

    def get_state(x: int, y: int, z: int) -> str:
        if 0 <= x < width and 0 <= y < height and 0 <= z < length:
            return palette.get(blocks[y * width * length + z * width + x], "minecraft:air")
        return "minecraft:air"

    # Pass 1: collect visible (non-air, non-interior) blocks
    air_count = interior_count = 0
    visible: dict = {}
    for i, block_id in enumerate(blocks):
        state = palette.get(block_id, "minecraft:air")
        if "air" in state:
            air_count += 1
            continue
        y = i // (width * length); rem = i % (width * length)
        z = rem // width;          x = rem % width
        ns = (get_state(x+1,y,z), get_state(x-1,y,z),
              get_state(x,y+1,z), get_state(x,y-1,z),
              get_state(x,y,z+1), get_state(x,y,z-1))
        if all("air" not in n and not is_transparent(n) for n in ns):
            interior_count += 1
            continue
        visible[(x, y, z)] = state

    # max_entities is passed in as a parameter
    method = ""
    # Each entry is ((x,y,z,w,h,d,state), effective_scale)
    box_scale_pairs: list = []

    # Pass 2: exact greedy mesh
    boxes = greedy_mesh(visible, width, height, length)
    if len(boxes) <= max_entities:
        box_scale_pairs = [(b, SCALE) for b in boxes]
        method = "exact greedy mesh"

    # Pass 3: category-simplified greedy mesh
    if not box_scale_pairs:
        cat_vis = {pos: categorize(s) for pos, s in visible.items()}
        boxes = greedy_mesh(cat_vis, width, height, length)
        if len(boxes) <= max_entities:
            box_scale_pairs = [(b, SCALE) for b in boxes]
            method = "category greedy mesh"

    # Pass 4: edge-preserving downsampling
    # Edge blocks (2+ axis directions with air) stay at full resolution.
    # Flat surface blocks (1 axis direction) are downsampled to meet the budget.
    if not box_scale_pairs:
        edge_vis: dict = {}
        surf_vis: dict = {}
        for (x, y, z), state in visible.items():
            cat = categorize(state)
            has_x = "air" in get_state(x+1,y,z) or "air" in get_state(x-1,y,z)
            has_y = "air" in get_state(x,y+1,z) or "air" in get_state(x,y-1,z)
            has_z = "air" in get_state(x,y,z+1) or "air" in get_state(x,y,z-1)
            if has_x + has_y + has_z >= 2:
                edge_vis[(x, y, z)] = cat
            else:
                surf_vis[(x, y, z)] = cat

        edge_boxes = greedy_mesh(edge_vis, width, height, length)

        surf_voxel = 1
        while True:
            if surf_voxel == 1:
                si, svw, svh, svl = surf_vis, width, height, length
            else:
                si, svw, svh, svl = voxel_downsample(surf_vis, surf_voxel)
            surf_boxes = greedy_mesh(si, svw, svh, svl)
            if len(edge_boxes) + len(surf_boxes) <= max_entities or surf_voxel >= 8:
                break
            surf_voxel += 1

        boxes = edge_boxes + surf_boxes
        box_scale_pairs = ([(b, SCALE) for b in edge_boxes] +
                           [(b, SCALE * surf_voxel) for b in surf_boxes])
        method = f"edge-preserving (edge full-res, surface voxel={surf_voxel})"

    # Pass 5: full voxel downsampling as absolute last resort
    if len(box_scale_pairs) > max_entities * 2:
        voxel_size = 1
        while True:
            voxel_size += 1
            ds, vw, vh, vl = voxel_downsample(visible, voxel_size)
            boxes = greedy_mesh(ds, vw, vh, vl)
            if len(boxes) <= max_entities or voxel_size >= 8:
                break
        box_scale_pairs = [(b, SCALE * voxel_size) for b in boxes]
        method = f"full voxel downsampling (size={voxel_size})"

    root_tag = f"{tag}_root"
    part_tag = f"{tag}_part"
    command = make_grouped_summon(box_scale_pairs, root_tag, part_tag, rotation_deg)
    out_path.write_text(command, encoding="utf-8")

    entity_count = len(box_scale_pairs)
    print(f"Schematic size   : {width} x {height} x {length}  ({total} blocks total)")
    print(f"Air skipped      : {air_count}")
    print(f"Interior culled  : {interior_count}")
    print(f"Visible blocks   : {len(visible)}  (budget: <={max_entities})")
    print(f"Method chosen    : {method}")
    print(f"Final entities   : {entity_count}  ({100*(1-entity_count/max(len(visible),1)):.0f}% reduction)")
    print(f"Command length   : {len(command):,} chars")
    print(f"Output           : {out_path}")
    print(f"Root tag         : {root_tag}")
    print(f"Part tag         : {part_tag}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Convert a .schem file to a Minecraft .mcfunction of block display entities.")
    parser.add_argument("schem",                                    help="Input .schem file")
    parser.add_argument("output",        nargs="?", default=None,   help="Output .mcfunction file (default: spawn_<name>.mcfunction)")
    parser.add_argument("-r", "--rotation",  type=float, default=ROTATION_Y_DEG, help="Clockwise Y rotation in degrees (default: %(default)s)")
    parser.add_argument("-m", "--max-entities", type=int, default=MAX_ENTITIES,  help="Max block display entities (default: %(default)s)")
    args = parser.parse_args()

    schem = Path(args.schem)
    out   = Path(args.output) if args.output else Path(f"spawn_{schem.stem}.mcfunction")
    convert(schem, out, args.rotation, args.max_entities)
