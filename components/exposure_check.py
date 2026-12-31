"""Exposure check of a short test session (user-requested Dec 2026): is the
star saturated, and how long can the exposure be at that gain?

The Siril script of Dwarfium Scope Archive (Dwarfium Archive Selector) has a
"Check exposure" button; this is its measure, without Siril nor plate solve,
right after the test session: a few raw FITS are read from the Dwarf (HTTP,
else its FTP - kept in memory, nothing written on the PC), the user clicks
the star in the first one, and its peak is compared to the level where the
sensor is no longer linear. The signal is proportional to the exposure, hence
the longest one at that gain.

Same values as the script (version 1.0.7), to give the same answer: the green
channel (mean of the two green pixels, an image half the size), 12-bit data
with stars taken as saturated above 3300 ADU, the longest exposure for a peak
at 80 % of it, the shortest answer of the frames (the peak changes with the
seeing).

The star is followed in the other frames by the shift between the images (no
plate solve). A mosaic isn't handled: its panels don't show the same stars."""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

from components import dwarf_media

# Frames read from the Dwarf (about 17 MB each on a Dwarf 3). 5: a star on few
# pixels has a peak that depends on where it falls on them (user's DY Peg on a
# Mini, Dec 2026: 1831 to 2706 ADU over 3 frames, same S/N)
FRAMES = 5
SATURATION_ADU = 3300       # 12-bit data (4095), not linear well before
CLIPPED_ADU = 4090          # a pixel there is clipped (4095): its real level is unknown
TARGET_SHARE = 0.8          # peak wanted at most, as a share of it

_FITS_BLOCK = 2880
_ALIGN_SIZE = 512           # px of the square around the star compared between frames
_CUT_HALF = 40              # px, half the side of the close-up shown


class CheckError(Exception):
    """key: its text in the locale files (exposure_check_err_<key>)."""

    def __init__(self, key: str):
        super().__init__(key)
        self.key = key


@dataclass
class Frame:
    name: str
    cards: dict
    green: object            # 2-D float32 array
    brightest: object        # same size: the brighter of the two green pixels


@dataclass
class Star:
    x: int
    y: int
    peak: float
    background: float
    snr: float
    clipped: bool = False    # a green pixel of its peak at the sensor's maximum


@dataclass
class Result:
    stars: list = field(default_factory=list)      # one Star or None per frame
    saturated: int = 0                             # frames above SATURATION_ADU
    clipped: int = 0                               # those at the sensor's maximum
    # None: clipped, or exposure unknown. Approximate when saturated: the sensor
    # is a few % off linear there, the 20 % margin covers it
    longest_s: float | None = None


# ------------------------------------------------------------------- FITS


def _natural_key(name: str) -> list:
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", name)]


def raw_names(names: list[str]) -> list[str]:
    """The session's own shots, in order: not its stacks nor failed ones."""
    return sorted(
        (n for n in names if n.lower().endswith(".fits") and not n.lower().startswith(("stacked", "failed_"))),
        key=_natural_key,
    )


def spread(names: list[str], count: int = FRAMES) -> list[str]:
    """`count` names spread over the session, first and last included."""
    if len(names) <= count:
        return list(names)
    return [names[round(i * (len(names) - 1) / (count - 1))] for i in range(count)]


def parse_fits(data: bytes):
    """(cards, 2-D float32 array) of a raw 16-bit FITS; ValueError when it is
    something else, or not complete."""
    import numpy as np

    cards: dict[str, str] = {}
    offset, end = 0, False
    while not end:
        block = data[offset:offset + _FITS_BLOCK]
        if len(block) < _FITS_BLOCK:
            raise ValueError("no END card")
        offset += _FITS_BLOCK
        for i in range(0, _FITS_BLOCK, 80):
            card = block[i:i + 80].decode("ascii", "replace")
            key = card[:8].strip()
            if key == "END":
                end = True
                break
            if card[8:10] == "= ":
                value = card[10:].strip()
                cards[key] = value[1:].split("'", 1)[0].strip() if value.startswith("'") \
                    else value.split("/", 1)[0].strip()
    if cards.get("SIMPLE") != "T" or cards.get("BITPIX") != "16" or cards.get("NAXIS") != "2":
        raise ValueError("not a raw 16-bit image")
    width, height = int(cards["NAXIS1"]), int(cards["NAXIS2"])
    if len(data) < offset + 2 * width * height:
        raise ValueError("file not complete")
    pixels = np.frombuffer(data, dtype=">i2", count=width * height, offset=offset).reshape(height, width)
    return cards, pixels.astype("float32") * float(cards.get("BSCALE") or 1) + float(cards.get("BZERO") or 0)


def green_channel(pixels, pattern: str = "RGGB"):
    """(mean, brighter) of the two green pixels of each 2x2 cell - one of them
    can be clipped with a mean well under the maximum."""
    import numpy as np

    height, width = pixels.shape[0] // 2 * 2, pixels.shape[1] // 2 * 2
    p = pixels[:height, :width]
    if (pattern or "RGGB").upper().startswith("G"):      # GRBG, GBRG
        a, b = p[0::2, 0::2], p[1::2, 1::2]
    else:                                                # RGGB, BGGR
        a, b = p[0::2, 1::2], p[1::2, 0::2]
    return (a + b) / 2, np.maximum(a, b)


def _number(cards: dict, key: str) -> float | None:
    try:
        return float(cards[key])
    except (KeyError, ValueError):
        return None


def exposure_s(frame: Frame) -> float | None:
    value = _number(frame.cards, "EXPTIME")
    return value if value and value > 0 else None


def load_frames(dwarf_ip: str, folder: str, progress=None) -> list[Frame]:
    """A few raw frames of a session's folder (blocking). progress(done,
    total). A file that can't be read (still being written) is left out."""
    folder = folder.rstrip("/")
    names = dwarf_media.list_session_files(dwarf_ip, folder)
    if not names:
        raise CheckError("list")
    chosen = spread(raw_names(names))
    if not chosen:
        raise CheckError("no_fits")
    frames = []
    for i, name in enumerate(chosen):
        if progress is not None:
            progress(i, len(chosen))
        data = dwarf_media.fetch(dwarf_ip, f"{folder}/{name}")
        try:
            cards, pixels = parse_fits(data or b"")
        except (ValueError, KeyError):
            continue
        frames.append(Frame(name, cards, *green_channel(pixels, cards.get("BAYERPAT", ""))))
    if not frames:
        raise CheckError("read")
    return frames


# ---------------------------------------------------------------- measures


def find_star(green, x: float, y: float, search_r: int) -> Star | None:
    """The brightest star within search_r of x, y, None when there is none
    (peak under 5 sigma of the sky around, or a lone hot pixel). Measured as
    the Siril script does (its _star_measure): sky from a ring of 12-20 px,
    signal / noise in a circle of 4 px with 1 e-/ADU - but the peak within 1 px
    of the centre, not 3: on long exposures a hot pixel next to the star was
    taken for it."""
    import numpy as np

    height, width = green.shape
    x, y = int(round(x)), int(round(y))
    if not (0 <= x < width and 0 <= y < height):
        return None
    x0, y0 = max(0, x - search_r), max(0, y - search_r)
    box = green[y0:y + search_r + 1, x0:x + search_r + 1]
    gy, gx = np.mgrid[y0:y0 + box.shape[0], x0:x0 + box.shape[1]]
    # Brightest 3x3 sum, its brightest pixel counted as the second one: a hot
    # pixel alone neither passes for the star nor pulls its centre
    padded = np.pad(box, 1, mode="edge")
    cells = np.sort(np.stack([padded[dy:dy + box.shape[0], dx:dx + box.shape[1]]
                              for dy in range(3) for dx in range(3)]), axis=0)
    smooth = cells[:8].sum(axis=0) + cells[7]
    smooth = np.where(np.hypot(gx - x, gy - y) <= search_r, smooth, -np.inf)
    iy, ix = np.unravel_index(int(np.argmax(smooth)), smooth.shape)
    cx, cy = x0 + int(ix), y0 + int(iy)

    x0, y0 = max(0, cx - 20), max(0, cy - 20)
    cut = green[y0:cy + 21, x0:cx + 21]
    gy, gx = np.mgrid[y0:y0 + cut.shape[0], x0:x0 + cut.shape[1]]
    dist = np.hypot(gx - cx, gy - cy)
    ring = cut[(dist >= 12) & (dist <= 20)]
    if ring.size < 20:
        return None
    background = float(np.median(ring))
    sigma = float(1.4826 * np.median(np.abs(ring - background)))
    peak = float(cut[dist < 1.5].max())
    if sigma <= 0 or peak - background < 5 * sigma or (cut[dist <= 1.5] > background + 3 * sigma).sum() < 3:
        return None
    aperture = cut[dist <= 4]
    flux = float((aperture - background).sum())
    noise = (aperture.size * sigma ** 2 + max(flux, 0.0)) ** 0.5
    return Star(cx, cy, peak, background, flux / noise if noise > 0 else 0.0)


def shift_between(first, other, x: int, y: int) -> tuple[int, int]:
    """(dx, dy) of `other` against `first`, in px, from the square around
    x, y (phase correlation): tracking drift and dithering."""
    import numpy as np

    height, width = first.shape
    size = min(_ALIGN_SIZE, height, width)
    x0 = min(max(0, x - size // 2), width - size)
    y0 = min(max(0, y - size // 2), height - size)

    def _stars(image):
        cut = image[y0:y0 + size, x0:x0 + size]
        median = float(np.median(cut))
        sigma = float(1.4826 * np.median(np.abs(cut - median))) or 1.0
        # Stars only, none much brighter than the others: neither the sky's
        # gradient nor the noise nor one star decides
        cut = np.clip((cut - median) / sigma - 4, 0, 30)
        # Hot pixels don't move with the sky: a star spreads over its neighbours
        neighbours = sum(np.roll(cut, s, axis=a) for s in (-1, 1) for a in (0, 1))
        cut = np.where(neighbours > 0, cut, 0)
        window = np.hanning(size)
        return cut * window[:, None] * window[None, :]

    product = np.fft.rfft2(_stars(other)) * np.conj(np.fft.rfft2(_stars(first)))
    corr = np.fft.irfft2(product / (np.abs(product) + 1e-9), s=(size, size))
    # Summed over 3x3: a shift is rarely a whole number of pixels
    corr = sum(np.roll(corr, (sy, sx), axis=(0, 1)) for sy in (-1, 0, 1) for sx in (-1, 0, 1))
    iy, ix = np.unravel_index(int(np.argmax(corr)), corr.shape)
    dy, dx = int(iy), int(ix)
    return (dx - size if dx > size // 2 else dx, dy - size if dy > size // 2 else dy)


def measure(frames: list[Frame], x: float, y: float, search_r: int) -> Result | None:
    """The star clicked at x, y (green image of the first frame), in every
    frame. None when no star is there."""
    first = find_star(frames[0].green, x, y, search_r)
    if first is None:
        return None
    result = Result(stars=[first])
    for frame in frames[1:]:
        star = None
        if frame.green.shape == frames[0].green.shape:
            dx, dy = shift_between(frames[0].green, frame.green, first.x, first.y)
            star = find_star(frame.green, first.x + dx, first.y + dy, 5)
        result.stars.append(star)
    longest = []
    for frame, star in zip(frames, result.stars):
        if star is None:
            continue
        if star.peak >= SATURATION_ADU:
            result.saturated += 1
            # Its centre only: a hot pixel nearby says nothing of the star
            around = frame.brightest[max(0, star.y - 1):star.y + 2, max(0, star.x - 1):star.x + 2]
            star.clipped = float(around.max()) >= CLIPPED_ADU
            if star.clipped:
                result.clipped += 1
                continue
        exposure = exposure_s(frame)
        if exposure:
            longest.append(
                exposure * (TARGET_SHARE * SATURATION_ADU - star.background) / (star.peak - star.background))
    if longest and not result.clipped and min(longest) > 0:
        result.longest_s = min(longest)
    return result


def _seconds(name: str) -> float | None:
    try:
        top, _, bottom = name.partition("/")
        return float(top) / float(bottom or 1)
    except (ValueError, ZeroDivisionError):
        return None


def exposure_to_use(longest_s: float, names: list[str]) -> tuple[str | None, bool]:
    """(the longest of the Dwarf's exposures within longest_s, whether it is
    the longest this Dwarf has); (None, False) when all are too long."""
    values = sorted((s, n) for s, n in ((_seconds(n), n) for n in names) if s)
    fitting = [n for s, n in values if s <= longest_s]
    if not fitting:
        return None, False
    return fitting[-1], fitting[-1] == values[-1][1]


# ------------------------------------------------------------------ images


def _stretched(green):
    """8-bit view of the image: the sky dark grey, faint stars visible."""
    import numpy as np
    from PIL import Image

    sample = green[::4, ::4]
    median = float(np.median(sample))
    sigma = float(1.4826 * np.median(np.abs(sample - median))) or 1.0
    scaled = np.clip((green - (median - 2 * sigma)) / (60 * sigma), 0, 1)
    return Image.fromarray((np.arcsinh(20 * scaled) / np.arcsinh(20) * 255).astype("uint8"))


def _jpeg(image) -> bytes:
    out = io.BytesIO()
    image.save(out, "JPEG", quality=85)
    return out.getvalue()


def view_jpeg(frame: Frame) -> bytes:
    """The whole green image, at its own size: a click gives its pixels."""
    return _jpeg(_stretched(frame.green))


def close_up_jpeg(frame: Frame, star: Star) -> bytes:
    """The star with its surroundings, centred (black past the edges), 4
    times larger."""
    from PIL import Image

    half = _CUT_HALF
    cut = _stretched(frame.green).crop((star.x - half, star.y - half, star.x + half + 1, star.y + half + 1))
    return _jpeg(cut.resize((4 * cut.width, 4 * cut.height), Image.Resampling.NEAREST))


def close_up_offset(image_x: float, image_y: float) -> tuple[float, float]:
    """A click in the close-up, as an offset in px from its star."""
    return image_x / 4 - _CUT_HALF - 0.5, image_y / 4 - _CUT_HALF - 0.5
