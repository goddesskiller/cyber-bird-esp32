"""
生成赛博鸟叫专用超轻量内存字体 `tf_card_ready/NotoSansSC_mini.ttf`（约 300~500 KB）
- 扫描所有 666 种浙江鸟的 meta.txt（中文名、生僻字拼音、英文名、学名）
- 扫描固件所有 UI 中文文案与符号
- 使用 fontTools 从 16.9 MB 的 NotoSansSC.ttf 裁剪出 100% 完整子集，开机可整体加载到 ESP32-S3 的 8MB PSRAM 内存，
  运行期实现彻底 0 次 TF 卡字体读取！
"""
from __future__ import annotations

import re
from pathlib import Path

from fontTools import subset

ROOT = Path(__file__).resolve().parent.parent
TF_DIR = ROOT / "tf_card_ready"
SRC_FONT = TF_DIR / "NotoSansSC.ttf"
DST_FONT = TF_DIR / "NotoSansSC_mini.ttf"


def collect_chars() -> str:
    chars: set[str] = set()

    # 1. 全部可见 ASCII（数字、英文字母、标点）
    for cp in range(0x20, 0x7F):
        chars.add(chr(cp))

    # 2. 全部汉语拼音带声调字母 + 常用 UI 符号
    extra = (
        "āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜüĀÁǍÀĒÉĚÈĪÍǏÌŌÓǑÒŪÚǓÙ"
        "★☆♥♡▶⏸◀⏮⏭−×÷∞♫♪·！？，。：；、（）「」【】→←↑↓⚡…"
        "猜鸟合唱收藏夹已藏开始暂停上一只下一只叫声连续静音"
        "森林晨鸣稀疏林间热闹换一批图鉴杭州听声音猜猜是谁"
        "点问号重听轻点这里揭晓答案回图鉴已猜只公园常见郊野可见稀有偶见"
        "正在切换到另一系统未检测到另一系统单系统固件切换系统失败"
        "正在录音聆听鸟叫识别中离线模式连热点可识鸟贴纸读取失败"
        "暂无资料缓冲不足板载麦克风录音失败"
    )
    chars.update(extra)

    # 3. 扫描 666 种浙江鸟 meta.txt 里的每一个字符
    birds_dir = TF_DIR / "birds"
    if birds_dir.exists():
        for meta in birds_dir.glob("*/meta.txt"):
            text = meta.read_text(encoding="utf-8", errors="ignore")
            for line in text.splitlines():
                if line.startswith(("zh=", "en=", "scientific=")):
                    chars.update(line.split("=", 1)[1])

    # 4. 扫描固件源码中所有中文字符串字面量
    src_dir = ROOT / "esp32-perch" / "src"
    if src_dir.exists():
        for cpp in src_dir.glob("*.cpp"):
            text = cpp.read_text(encoding="utf-8", errors="ignore")
            for m in re.findall(r'"([^"\\]*(?:\\.[^"\\]*)*)"', text):
                for ch in m:
                    if ord(ch) >= 0x20:
                        chars.add(ch)

    return "".join(sorted(chars))


def main() -> None:
    if not SRC_FONT.exists():
        raise FileNotFoundError(f"未找到源字体: {SRC_FONT}")

    text = collect_chars()
    print(f"收集到不重复字符数: {len(text)}")

    options = subset.Options()
    options.layout_features = ["*"]
    options.name_IDs = ["*"]
    options.drop_tables += ["DSIG"]
    options.desubroutinize = True

    font = subset.load_font(str(SRC_FONT), options)
    subsetter = subset.Subsetter(options=options)
    subsetter.populate(text=text)
    subsetter.subset(font)
    subset.save_font(font, str(DST_FONT), options)
    font.close()

    src_mb = SRC_FONT.stat().st_size / (1024 * 1024)
    dst_kb = DST_FONT.stat().st_size / 1024
    print(f"裁剪完成: {SRC_FONT.name} ({src_mb:.2f} MB) -> {DST_FONT.name} ({dst_kb:.1f} KB)")


if __name__ == "__main__":
    main()
