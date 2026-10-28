import asyncio
import struct
import zlib

from app.services.providers.common import ImageSpec, RenderedImage
from app.services.providers.image_generation.base import ImageGenerationProvider

# Small stand-in frames per aspect ratio (width, height), so mock backgrounds keep the shape
# a real panorama would have.
_MOCK_SIZES = {"4:5": (160, 200), "3:2": (300, 200), "21:9": (420, 180), "1:1": (180, 180), "3:4": (150, 200), "16:9": (320, 180)}


def _png(width: int, height: int, seed: int) -> bytes:
    """A dark left-to-right gradient PNG: a mock panorama visibly runs on across slides."""
    hue_shift = seed % 60
    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            t = x / max(width - 1, 1)
            v = 1 - abs(y / max(height - 1, 1) - 0.5)
            row += bytes((int((20 + 50 * t + hue_shift) * v), int((60 + 40 * (1 - t)) * v), int((110 + 60 * t) * v)))
        rows.append(bytes(row))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b"")


class MockImageGenerationProvider(ImageGenerationProvider):
    async def generate_images(self, prompt: str, count: int) -> list[str]:
        slug = prompt.lower().replace(" ", "-")[:40]
        return [f"https://placeholder.medscribe.local/images/{slug}-{i}.png" for i in range(count)]

    async def generate_images_from_specs(self, specs: list[ImageSpec]) -> list[str]:
        return list(await asyncio.gather(*(self._generate_one(i, spec) for i, spec in enumerate(specs))))

    async def _generate_one(self, index: int, spec: ImageSpec) -> str:
        slug = spec.subject.lower().replace(" ", "-")[:40]
        return f"https://placeholder.medscribe.local/images/{slug}-{index}.png"

    async def render_images(self, specs: list[ImageSpec]) -> list[RenderedImage]:
        return [
            RenderedImage(data=_png(*_MOCK_SIZES.get(spec.aspect_ratio, (160, 200)), seed=(spec.seed or 0) + i * 17),
                          content_type="image/png")
            for i, spec in enumerate(specs)
        ]
