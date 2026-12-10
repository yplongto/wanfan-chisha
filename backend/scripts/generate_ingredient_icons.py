#!/usr/bin/env python3
"""Generate 200x200 warm-tone ingredient PNG icons into backend/app/data/ingredient_icons."""

import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "backend/app/data/ingredient_icons"

# Warm-tone editorial food palette matching master miniprogram (#FAF4EF, #4B2510, #B84021, #304E38)
ICONS: dict[str, tuple[str, str, str]] = {
    # slug: (bg_hex, accent_hex, inner_svg)
    "tomato": (
        "#FDF1EC", "#D94B38",
        """<circle cx="100" cy="112" r="52" fill="#DC4C38"/>
        <ellipse cx="82" cy="94" rx="15" ry="9" transform="rotate(-24 82 94)" fill="#F79484" opacity="0.72"/>
        <path d="M100 60 C94 46,80 42,72 48 C83 52,88 58,92 65 C79 61,67 66,62 74 C76 72,88 71,96 69 C100 77,108 83,115 83 C111 74,109 69,109 67 C120 69,130 68,138 62 C127 58,117 58,108 61 C113 53,119 47,125 45 C115 43,105 47,100 60 Z" fill="#3C7D4C"/>"""
    ),
    "egg": (
        "#FBF5EA", "#E6A832",
        """<ellipse cx="80" cy="112" rx="34" ry="44" transform="rotate(-14 80 112)" fill="#F6DFC4" stroke="#E2B98B" stroke-width="3"/>
        <ellipse cx="70" cy="96" rx="7" ry="13" transform="rotate(-14 70 96)" fill="#FFF8EE" opacity="0.8"/>
        <path d="M98 118 C92 98,112 82,130 88 C146 93,156 108,152 126 C148 144,126 156,108 148 C98 144,102 132,98 118 Z" fill="#FFFFFF" stroke="#EADBC8" stroke-width="3"/>
        <circle cx="124" cy="119" r="17" fill="#F29F24"/>
        <circle cx="118" cy="113" r="5" fill="#FFD479" opacity="0.85"/>"""
    ),
    "greens": (
        "#EEF5EC", "#3A7D4C",
        """<path d="M92 152 C74 134,54 114,56 84 C58 62,74 52,92 62 C104 70,104 94,100 116" fill="#4C965B"/>
        <path d="M108 152 C126 134,146 114,144 84 C142 62,126 52,108 62 C96 70,96 94,100 116" fill="#3B7E4A"/>
        <path d="M100 156 C86 134,82 96,86 64 C90 48,110 48,114 64 C118 96,114 134,100 156 Z" fill="#62AC6B"/>
        <path d="M88 152 C92 132,94 114,96 96 L104 96 C106 114,108 132,112 152 Q100 162 88 152 Z" fill="#E9F2E2"/>"""
    ),
    "cabbage": (
        "#EFF6EC", "#5C9956",
        """<circle cx="100" cy="108" r="52" fill="#82BC72"/>
        <path d="M58 92 C66 64,98 54,122 66 C138 74,146 92,140 116 C128 96,104 90,82 98 C68 103,60 112,56 122 C52 112,54 102,58 92 Z" fill="#A2D18E"/>
        <path d="M74 148 C78 122,90 106,100 94 C110 106,122 122,126 148 Q100 160 74 148 Z" fill="#EEF6E6"/>
        <path d="M100 94 L100 154 M100 116 L84 106 M100 124 L116 114" stroke="#CBE3B8" stroke-width="4" stroke-linecap="round"/>"""
    ),
    "broccoli": (
        "#EDF4EC", "#2F6B43",
        """<path d="M84 118 L80 154 Q100 162 120 154 L116 118 Z" fill="#89BA76"/>
        <path d="M94 118 L92 152 M106 118 L108 152" stroke="#A7D194" stroke-width="4" stroke-linecap="round"/>
        <circle cx="72" cy="96" r="24" fill="#357548"/>
        <circle cx="128" cy="96" r="24" fill="#2D663E"/>
        <circle cx="88" cy="74" r="26" fill="#418854"/>
        <circle cx="116" cy="76" r="25" fill="#377A4A"/>
        <circle cx="100" cy="96" r="26" fill="#49945D"/>"""
    ),
    "pork": (
        "#FBF0EE", "#C95A53",
        """<rect x="46" y="70" width="108" height="72" rx="22" fill="#D46058"/>
        <rect x="46" y="70" width="108" height="16" rx="8" fill="#E8B89A"/>
        <path d="M46 96 Q78 90 104 96 T154 94 L154 108 Q124 112 96 108 T46 110 Z" fill="#FBE6DF"/>
        <path d="M46 122 Q80 118 110 124 T154 120 L154 130 Q118 134 88 130 T46 132 Z" fill="#F8DDD5" opacity="0.9"/>"""
    ),
    "ribs": (
        "#FAF0EC", "#B84E3B",
        """<g transform="rotate(-18 100 106)">
        <rect x="44" y="82" width="112" height="46" rx="20" fill="#C45642"/>
        <rect x="52" y="88" width="96" height="12" rx="6" fill="#E28570" opacity="0.5"/>
        <circle cx="56" cy="105" r="9" fill="#FAF2E8"/>
        <circle cx="85" cy="105" r="9" fill="#FAF2E8"/>
        <circle cx="115" cy="105" r="9" fill="#FAF2E8"/>
        <circle cx="144" cy="105" r="9" fill="#FAF2E8"/>
        </g>"""
    ),
    "beef": (
        "#F9ECEA", "#9E362C",
        """<path d="M52 108 C46 82,70 60,104 62 C136 64,156 84,150 112 C144 138,118 152,88 148 C64 145,56 128,52 108 Z" fill="#A93C32"/>
        <path d="M64 106 C60 88,78 72,102 74 C126 76,140 90,136 110 C132 128,112 138,90 135 C72 132,66 120,64 106 Z" fill="#C24C41"/>
        <path d="M74 96 C88 90,104 94,116 86 M80 116 C98 112,114 118,128 108 M96 78 C98 96,94 114,100 130" stroke="#F6DDD6" stroke-width="4" stroke-linecap="round" fill="none" opacity="0.88"/>"""
    ),
    "chicken": (
        "#FBF3E8", "#D4813B",
        """<g transform="rotate(-24 100 104)">
        <rect x="116" y="96" width="38" height="16" rx="8" fill="#F5E9D6" stroke="#DFCBB0" stroke-width="3"/>
        <circle cx="154" cy="97" r="9" fill="#F5E9D6"/>
        <circle cx="154" cy="111" r="9" fill="#F5E9D6"/>
        <path d="M50 104 C50 76,78 66,104 76 C122 83,128 96,128 104 C128 112,122 125,104 132 C78 142,50 132,50 104 Z" fill="#DD8D44"/>
        <ellipse cx="82" cy="90" rx="18" ry="8" fill="#F3B878" opacity="0.65"/>
        </g>"""
    ),
    "fish": (
        "#EEF4F7", "#487E9C",
        """<path d="M138 104 L162 80 L156 104 L162 128 Z" fill="#5D93B0"/>
        <path d="M40 104 C54 74,94 66,126 84 C138 91,146 99,148 104 C146 109,138 117,126 124 C94 142,54 134,40 104 Z" fill="#6EA3BF"/>
        <path d="M44 104 C62 118,96 124,132 112 C112 132,70 132,44 104 Z" fill="#DCEAF2" opacity="0.85"/>
        <circle cx="64" cy="98" r="5" fill="#2A4454"/>
        <path d="M88 86 Q96 104 88 122 M106 88 Q114 104 106 120" stroke="#4D809C" stroke-width="3" fill="none" stroke-linecap="round"/>"""
    ),
    "shrimp": (
        "#FDF1EB", "#E36B42",
        """<path d="M126 132 C104 152,66 144,58 114 C50 86,70 58,100 58 C126 58,144 74,142 96 C140 112,124 120,110 114 C98 109,94 96,102 88 C108 82,116 86,116 92" fill="none" stroke="#E56F46" stroke-width="24" stroke-linecap="round"/>
        <path d="M74 82 L88 92 M66 108 L82 108 M82 132 L94 120" stroke="#F8C2AA" stroke-width="4" stroke-linecap="round"/>
        <path d="M132 128 L152 138 L142 152 Z" fill="#D95B34"/>
        <circle cx="132" cy="84" r="4" fill="#4B2510"/>"""
    ),
    "tofu": (
        "#FAF6EE", "#C9A86C",
        """<polygon points="100,56 152,82 100,108 48,82" fill="#FFFDF8" stroke="#E5D8C1" stroke-width="3" stroke-linejoin="round"/>
        <polygon points="48,82 100,108 100,152 48,126" fill="#F4EAD9" stroke="#E5D8C1" stroke-width="3" stroke-linejoin="round"/>
        <polygon points="152,82 100,108 100,152 152,126" fill="#EADCC3" stroke="#DFCFAF" stroke-width="3" stroke-linejoin="round"/>
        <ellipse cx="100" cy="80" rx="14" ry="6" fill="#5D9A5E" opacity="0.85"/>
        <ellipse cx="114" cy="85" rx="7" ry="4" fill="#47824A" opacity="0.85"/>"""
    ),
    "potato": (
        "#F9F3E7", "#B88A4F",
        """<ellipse cx="96" cy="108" rx="52" ry="38" transform="rotate(-16 96 108)" fill="#C99B62"/>
        <ellipse cx="82" cy="94" rx="18" ry="8" transform="rotate(-16 82 94)" fill="#DFB883" opacity="0.65"/>
        <circle cx="72" cy="116" r="3.5" fill="#9E723E"/>
        <circle cx="112" cy="96" r="3" fill="#9E723E"/>
        <circle cx="122" cy="118" r="3.5" fill="#9E723E"/>
        <circle cx="96" cy="126" r="2.5" fill="#9E723E"/>"""
    ),
    "carrot": (
        "#FDF2E8", "#E06A2B",
        """<g transform="rotate(34 100 106)">
        <path d="M84 62 Q100 54 116 62 L106 154 Q100 164 94 154 Z" fill="#E87430"/>
        <path d="M88 86 L104 86 M90 108 L108 108 M93 128 L105 128" stroke="#C5561B" stroke-width="3.5" stroke-linecap="round"/>
        <path d="M100 58 C92 42,80 38,76 44 M100 58 C100 40,100 34,100 34 M100 58 C108 42,120 38,124 44" stroke="#45874F" stroke-width="7" stroke-linecap="round" fill="none"/>
        </g>"""
    ),
    "radish": (
        "#F3F6F1", "#6D9C63",
        """<path d="M100 66 C82 66,72 82,74 108 C76 132,88 152,100 160 C112 152,124 132,126 108 C128 82,118 66,100 66 Z" fill="#FAF7F2" stroke="#DCD5C9" stroke-width="3"/>
        <path d="M76 86 C86 78,114 78,124 86 C122 72,112 66,100 66 C88 66,78 72,76 86 Z" fill="#95C47D"/>
        <path d="M100 66 C90 46,74 42,68 50 C80 54,88 60,94 66 M100 66 C110 46,126 42,132 50 C120 54,112 60,106 66 M100 66 L100 40" stroke="#44854E" stroke-width="7" stroke-linecap="round" fill="none"/>"""
    ),
    "eggplant": (
        "#F5EFF8", "#6F438A",
        """<path d="M116 68 C134 86,142 118,126 142 C110 160,78 156,66 136 C56 120,66 98,84 84 C96 74,104 66,116 68 Z" fill="#70428D"/>
        <ellipse cx="90" cy="116" rx="10" ry="22" transform="rotate(24 90 116)" fill="#9E73B8" opacity="0.5"/>
        <path d="M100 68 C108 58,122 58,130 68 L124 82 L114 74 L106 84 Z" fill="#468250"/>
        <path d="M116 62 C120 50,128 46,134 48" stroke="#468250" stroke-width="6" stroke-linecap="round" fill="none"/>"""
    ),
    "cucumber": (
        "#EEF6ED", "#3D854A",
        """<g transform="rotate(-34 100 104)">
        <rect x="44" y="84" width="112" height="38" rx="19" fill="#438F50"/>
        <rect x="52" y="90" width="96" height="9" rx="4.5" fill="#6BB374" opacity="0.55"/>
        <circle cx="68" cy="108" r="2.8" fill="#2A6335"/>
        <circle cx="94" cy="104" r="2.8" fill="#2A6335"/>
        <circle cx="120" cy="110" r="2.8" fill="#2A6335"/>
        <circle cx="136" cy="98" r="2.5" fill="#2A6335"/>
        </g>"""
    ),
    "melon": (
        "#EEF5F0", "#598F6C",
        """<ellipse cx="100" cy="108" rx="54" ry="44" fill="#649B76"/>
        <ellipse cx="100" cy="108" rx="34" ry="44" fill="#79AF8A" opacity="0.55"/>
        <ellipse cx="100" cy="112" rx="22" ry="18" fill="#EDF5EC"/>
        <circle cx="93" cy="110" r="2.5" fill="#C4B694"/>
        <circle cx="107" cy="110" r="2.5" fill="#C4B694"/>
        <circle cx="100" cy="118" r="2.5" fill="#C4B694"/>"""
    ),
    "pumpkin": (
        "#FCF2E6", "#DE7A24",
        """<path d="M100 66 C98 52,106 46,114 48" stroke="#4C7D46" stroke-width="8" stroke-linecap="round" fill="none"/>
        <ellipse cx="72" cy="112" rx="26" ry="38" fill="#DF7822"/>
        <ellipse cx="128" cy="112" rx="26" ry="38" fill="#DF7822"/>
        <ellipse cx="100" cy="112" rx="28" ry="42" fill="#EC8B2E"/>
        <ellipse cx="90" cy="96" rx="8" ry="16" fill="#F8B96A" opacity="0.55"/>"""
    ),
    "corn": (
        "#FCF6E4", "#E6B428",
        """<g transform="rotate(24 100 106)">
        <rect x="78" y="54" width="44" height="92" rx="22" fill="#F0BE32"/>
        <path d="M84 74 L116 74 M82 92 L118 92 M82 110 L118 110 M86 128 L114 128 M94 60 L94 140 M106 60 L106 140" stroke="#D19A19" stroke-width="2.5" opacity="0.65"/>
        <path d="M74 106 C64 128,76 154,100 156 C90 138,86 122,74 106 Z" fill="#5A9A58"/>
        <path d="M126 106 C136 128,124 154,100 156 C110 138,114 122,126 106 Z" fill="#468246"/>
        </g>"""
    ),
    "mushroom": (
        "#F8F2EC", "#9C7152",
        """<path d="M84 106 L80 148 Q100 158 120 148 L116 106 Z" fill="#EFE4D6" stroke="#D8C7B2" stroke-width="3"/>
        <path d="M46 110 C46 72,72 52,100 52 C128 52,154 72,154 110 Q100 120 46 110 Z" fill="#9E6E4C"/>
        <path d="M62 84 C74 70,96 66,112 72" stroke="#C49A78" stroke-width="6" stroke-linecap="round" fill="none" opacity="0.65"/>"""
    ),
    "pepper": (
        "#EEF6EC", "#3C8A4B",
        """<path d="M100 62 C100 50,108 46,114 48" stroke="#2F6E3B" stroke-width="7" stroke-linecap="round" fill="none"/>
        <path d="M72 72 C56 76,52 102,60 128 C66 148,82 154,100 148 C118 154,134 148,140 128 C148 102,144 76,128 72 C116 68,108 72,100 74 C92 72,84 68,72 72 Z" fill="#419450"/>
        <ellipse cx="78" cy="104" rx="8" ry="20" fill="#77BF81" opacity="0.55"/>"""
    ),
    "onion": (
        "#F8EFF4", "#A45B84",
        """<path d="M100 54 C96 72,62 82,62 114 C62 138,80 152,100 152 C120 152,138 138,138 114 C138 82,104 72,100 54 Z" fill="#A95F87"/>
        <path d="M100 56 C86 80,82 124,100 150 M100 56 C114 80,118 124,100 150" stroke="#D49AB9" stroke-width="3.5" fill="none" opacity="0.75"/>
        <path d="M96 54 L94 42 M100 54 L100 38 M104 54 L106 42" stroke="#6B9E5C" stroke-width="4" stroke-linecap="round"/>"""
    ),
    "scallion": (
        "#EFF6ED", "#498C4E",
        """<g transform="rotate(-30 100 104)">
        <rect x="76" y="48" width="12" height="106" rx="6" fill="#4E9653"/>
        <rect x="94" y="42" width="12" height="114" rx="6" fill="#3D7F44"/>
        <rect x="112" y="52" width="12" height="102" rx="6" fill="#63A866"/>
        <rect x="76" y="122" width="12" height="32" rx="6" fill="#F2F0E6"/>
        <rect x="94" y="124" width="12" height="32" rx="6" fill="#F7F5EC"/>
        <rect x="112" y="122" width="12" height="32" rx="6" fill="#F2F0E6"/>
        </g>"""
    ),
    "beans": (
        "#EEF6EC", "#52944B",
        """<path d="M56 134 C68 92,102 64,144 60" stroke="#4D9448" stroke-width="18" stroke-linecap="round" fill="none"/>
        <path d="M64 146 C82 112,112 88,150 84" stroke="#68AC5F" stroke-width="16" stroke-linecap="round" fill="none"/>
        <circle cx="84" cy="96" r="5" fill="#9ED18E"/>
        <circle cx="106" cy="78" r="5" fill="#9ED18E"/>
        <circle cx="128" cy="66" r="5" fill="#9ED18E"/>"""
    ),
    "lotus": (
        "#FAF2EC", "#C99A7E",
        """<circle cx="100" cy="104" r="52" fill="#EBD0BC" stroke="#D2AE93" stroke-width="4"/>
        <circle cx="100" cy="104" r="7" fill="#FAF2EC"/>
        <circle cx="100" cy="74" r="8" fill="#FAF2EC"/>
        <circle cx="126" cy="88" r="8" fill="#FAF2EC"/>
        <circle cx="126" cy="120" r="8" fill="#FAF2EC"/>
        <circle cx="100" cy="134" r="8" fill="#FAF2EC"/>
        <circle cx="74" cy="120" r="8" fill="#FAF2EC"/>
        <circle cx="74" cy="88" r="8" fill="#FAF2EC"/>"""
    ),
    "noodle": (
        "#FBF4E8", "#D49B4B",
        """<path d="M48 106 L152 106 C150 138,128 154,100 154 C72 154,50 138,48 106 Z" fill="#C45338"/>
        <rect x="78" y="150" width="44" height="8" rx="4" fill="#9E3B25"/>
        <path d="M58 104 C62 84,82 78,100 80 C118 78,138 84,142 104 Z" fill="#F2D18A"/>
        <path d="M72 98 Q86 86 100 98 T128 98" stroke="#D9A84E" stroke-width="4" fill="none" stroke-linecap="round"/>
        <path d="M88 54 L144 74 M94 46 L150 64" stroke="#6E472C" stroke-width="5" stroke-linecap="round"/>"""
    ),
    "rice": (
        "#FAF5EC", "#9C7B5C",
        """<path d="M56 106 C60 72,80 62,100 62 C120 62,140 72,144 106 Z" fill="#FFFFFF" stroke="#E8DFD1" stroke-width="3"/>
        <path d="M48 104 L152 104 C148 138,126 154,100 154 C74 154,52 138,48 104 Z" fill="#3C5E46"/>
        <circle cx="84" cy="84" r="3" fill="#E3D9C8"/>
        <circle cx="104" cy="76" r="3" fill="#E3D9C8"/>
        <circle cx="118" cy="88" r="3" fill="#E3D9C8"/>"""
    ),
    "dumpling": (
        "#FAF4E9", "#D6A86B",
        """<path d="M48 118 C48 80,74 64,100 64 C126 64,152 80,152 118 C142 136,122 142,100 142 C78 142,58 136,48 118 Z" fill="#F6E5C8" stroke="#DFC092" stroke-width="3"/>
        <path d="M62 82 Q72 96 68 106 M82 68 Q90 86 86 98 M100 64 Q104 84 100 96 M118 68 Q116 86 114 98 M136 82 Q128 96 132 106" stroke="#D9B47E" stroke-width="3.5" fill="none" stroke-linecap="round"/>"""
    ),
    "milk": (
        "#F0F5FA", "#5B8EC4",
        """<polygon points="74,50 126,50 134,74 66,74" fill="#D4E6F7" stroke="#A6C7E8" stroke-width="3" stroke-linejoin="round"/>
        <rect x="66" y="74" width="68" height="80" rx="10" fill="#FFFFFF" stroke="#A6C7E8" stroke-width="3"/>
        <rect x="68" y="102" width="64" height="28" fill="#5D92C9"/>
        <circle cx="100" cy="116" r="8" fill="#FFFFFF" opacity="0.9"/>"""
    ),
    "fruit": (
        "#FDF1EE", "#DC5346",
        """<path d="M100 64 C98 50,106 44,114 44" stroke="#6E4427" stroke-width="6" stroke-linecap="round" fill="none"/>
        <ellipse cx="118" cy="54" rx="13" ry="7" transform="rotate(-24 118 54)" fill="#4D9453"/>
        <path d="M100 72 C82 62,56 76,58 108 C60 138,80 156,96 150 C98 149,102 149,104 150 C120 156,140 138,142 108 C144 76,118 62,100 72 Z" fill="#DE5444"/>
        <ellipse cx="78" cy="98" rx="9" ry="16" transform="rotate(-14 78 98)" fill="#F79B8E" opacity="0.65"/>"""
    ),
    "seasoning": (
        "#F9F2EA", "#9C5B32",
        """<rect x="86" y="48" width="28" height="16" rx="5" fill="#B84021"/>
        <path d="M84 64 L116 64 L126 92 L126 146 C126 152,120 156,114 156 L86 156 C80 156,74 152,74 146 L74 92 Z" fill="#7D4322"/>
        <rect x="78" y="100" width="44" height="32" rx="6" fill="#FAF0E1"/>
        <line x1="88" y1="112" x2="112" y2="112" stroke="#B84021" stroke-width="4" stroke-linecap="round"/>
        <line x1="92" y1="122" x2="108" y2="122" stroke="#D1A986" stroke-width="3" stroke-linecap="round"/>"""
    ),
    "default": (
        "#FAF4EF", "#B84021",
        """<path d="M52 102 L148 102 L138 148 C136 154,130 158,124 158 L76 158 C70 158,64 154,62 148 Z" fill="#D49B6A"/>
        <path d="M72 102 C72 72,84 58,100 58 C116 58,128 72,128 102" stroke="#9E6234" stroke-width="7" fill="none" stroke-linecap="round"/>
        <circle cx="82" cy="96" r="14" fill="#DC4C38"/>
        <circle cx="116" cy="94" r="15" fill="#4C965B"/>
        <circle cx="100" cy="88" r="13" fill="#F0B834"/>
        <rect x="48" y="96" width="104" height="12" rx="6" fill="#B87A48"/>"""
    ),
}


def build_svg(bg: str, inner: str) -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="400" viewBox="0 0 200 200">'
        f'<rect width="200" height="200" fill="{bg}"/>'
        f"{inner}"
        "</svg>"
    )


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for slug, (bg, _accent, inner) in ICONS.items():
            svg_path = tmp_dir / f"{slug}.svg"
            svg_path.write_text(build_svg(bg, inner), encoding="utf-8")
            subprocess.run(
                ["qlmanage", "-t", "-s", "300", "-o", str(tmp_dir), str(svg_path)],
                check=True,
                capture_output=True,
            )
            raw_png = tmp_dir / f"{slug}.svg.png"
            out_png = OUT_DIR / f"{slug}.png"
            subprocess.run(
                ["sips", "-z", "180", "180", str(raw_png), "--out", str(out_png)],
                check=True,
                capture_output=True,
            )
    files = sorted(OUT_DIR.glob("*.png"))
    total_kb = sum(p.stat().st_size for p in files) / 1024
    print(f"Generated {len(files)} ingredient PNG icons ({total_kb:.1f} KB total) in {OUT_DIR}")


if __name__ == "__main__":
    main()
