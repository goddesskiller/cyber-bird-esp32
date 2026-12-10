import io
import struct

from PIL import Image, ImageOps

RGB565_BYTES = 224 * 224 * 2


def rgb565_from_webp(data: bytes, background=(16, 62, 82)) -> bytes:
    with Image.open(io.BytesIO(data)) as source:
        source = source.convert("RGBA")
        fitted = ImageOps.contain(source, (224, 224), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (224, 224), (*background, 255))
        canvas.alpha_composite(fitted, ((224 - fitted.width) // 2,
                                       (224 - fitted.height) // 2))
        rgb = canvas.convert("RGB")
    output = bytearray(RGB565_BYTES)
    for index, (red, green, blue) in enumerate(rgb.getdata()):
        value = ((red >> 3) << 11) | ((green >> 2) << 5) | (blue >> 3)
        struct.pack_into("<H", output, index * 2, value)
    if len(output) != RGB565_BYTES:
        raise RuntimeError("incorrect RGB565 size")
    return bytes(output)
