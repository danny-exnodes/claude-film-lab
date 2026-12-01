"""Minimal GeoTIFF / Cloud-Optimized GeoTIFF window reader (standard library + numpy; no GDAL, no rasterio).

Reads only the internal tiles (or strips) a window needs, from a local file or over HTTP Range requests, so a 6 km
window of a 1°x1° Copernicus DEM tile costs a few MB instead of 50 MB.

Supported: classic TIFF (II or MM; BigTIFF is refused with a clear error), first IFD (full resolution), tiled or
stripped, PlanarConfiguration 1 (chunky), 1 or 3 samples, uint8 / uint16 / int16 / uint32 / int32 / float32 / float64,
compression 1 (none), 5 (LZW, pure Python: slow, fine for small files), 8 / 32946 (deflate), predictor 1, 2
(horizontal) and 3 (floating point, Adobe TN3 byte planes). Geo tags: ModelPixelScale (33550), ModelTiepoint (33922),
GeoKeys (34735: EPSG, PixelIsPoint), GDAL_NODATA (42113).
"""
import math, struct, zlib

import numpy as np

TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8, 17: 8, 18: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 5: "II", 6: "b", 8: "h", 9: "i", 10: "ii", 11: "f", 12: "d", 16: "Q"}
HEAD = 1 << 16
DTYPES = {(8, 1): "u1", (16, 1): "u2", (16, 2): "i2", (32, 1): "u4", (32, 2): "i4", (32, 3): "f4", (64, 3): "f8",
          (8, 2): "i1"}


MAX_CHUNK = 64 << 20       # bytes: one decoded tile/strip, and one compressed chunk read (untrusted headers)
MAX_SIDE = 1 << 20         # pixels: image width/height a header may claim


class TiffError(Exception):
    """A file this reader cannot read (with the reason)."""


class FileSource:
    """Byte ranges of a local file."""

    def __init__(self, path):
        self.path, self.name, self.bytes_read = path, path, 0

    def read(self, offset, length):
        with open(self.path, "rb") as f:
            f.seek(offset)
            data = f.read(length)
        self.bytes_read += len(data)
        return data


class RangeSource:
    """Byte ranges of a remote file through HTTP Range requests (netfetch.Client: rate limit, retries)."""

    def __init__(self, url, client):
        self.url, self.name, self.client, self.bytes_read = url, url, client, 0

    def read(self, offset, length):
        if length <= 0:
            return b""
        data = self.client.get(self.url, {"Range": f"bytes={offset}-{offset + length - 1}"})
        if len(data) > length:                     # a server that ignored the Range header sent the whole file
            data = data[offset:offset + length]
        self.bytes_read += len(data)
        return data


def lzw_decode(data, limit=MAX_CHUNK):
    """TIFF LZW (MSB-first codes, 9-12 bits, ClearCode 256, EOI 257, early change); output capped at `limit` bytes."""
    out = bytearray()
    table = [bytes([i]) for i in range(256)] + [b"", b""]
    bits, pos, prev = 9, 0, None
    nbits = len(data) * 8
    buf = bytes(data) + b"\0\0\0"
    while pos + bits <= nbits:
        i = pos >> 3
        chunk = (buf[i] << 16) | (buf[i + 1] << 8) | buf[i + 2]
        code = (chunk >> (24 - (pos & 7) - bits)) & ((1 << bits) - 1)
        pos += bits
        if code == 256:
            table, bits, prev = table[:258], 9, None
            continue
        if code == 257:
            break
        if prev is None:
            if code >= len(table):
                raise TiffError("LZW: bad first code")
            entry = table[code]
        elif code < len(table):
            entry = table[code]
            table.append(prev + entry[:1])
        elif code == len(table):
            entry = prev + prev[:1]
            table.append(entry)
        else:
            raise TiffError("LZW: code out of range (damaged data)")
        out += entry
        prev = entry
        if len(out) >= limit:                  # damaged or hostile data: never decode more than one chunk needs
            return bytes(out[:limit])
        if len(table) >= (1 << bits) - 1 and bits < 12:
            bits += 1
    return bytes(out)


class Tiff:
    """The first IFD of a TIFF and its geo-referencing."""

    def __init__(self, src):
        self.src = src
        self._head = src.read(0, HEAD)
        h = self._head
        if len(h) < 8:
            raise TiffError(f"{src.name}: too short for a TIFF")
        if h[:2] == b"II":
            self.bo = "<"
        elif h[:2] == b"MM":
            self.bo = ">"
        else:
            raise TiffError(f"{src.name}: not a TIFF (no II/MM byte order mark)")
        magic = struct.unpack(self.bo + "H", h[2:4])[0]
        if magic == 43:
            raise TiffError(f"{src.name}: BigTIFF is not supported by this reader")
        if magic != 42:
            raise TiffError(f"{src.name}: not a TIFF (magic {magic})")
        off = struct.unpack(self.bo + "I", h[4:8])[0]
        self.tags = self._ifd(off)
        t = self.tags
        try:
            self.width, self.height = int(t[256][0]), int(t[257][0])
        except KeyError:
            raise TiffError(f"{src.name}: no ImageWidth/ImageLength")
        self.spp = int(t.get(277, (1,))[0])
        bps = t.get(258, (1,))
        self.bits = int(bps[0])
        if any(int(b) != self.bits for b in bps):
            raise TiffError(f"{src.name}: mixed BitsPerSample {bps}")
        self.sample_format = int(t.get(339, (1,))[0])
        key = (self.bits, self.sample_format)
        if key not in DTYPES:
            raise TiffError(f"{src.name}: {self.bits}-bit sample format {self.sample_format} is not supported")
        self.dtype = np.dtype(self.bo + DTYPES[key]) if self.bits > 8 else np.dtype(DTYPES[key])
        self.compression = int(t.get(259, (1,))[0])
        if self.compression not in (1, 5, 8, 32946):
            raise TiffError(f"{src.name}: compression {self.compression} is not supported (1 none, 5 LZW, 8 deflate)")
        self.predictor = int(t.get(317, (1,))[0])
        if self.predictor not in (1, 2, 3):
            raise TiffError(f"{src.name}: predictor {self.predictor} is not supported")
        if int(t.get(284, (1,))[0]) != 1 and self.spp > 1:
            raise TiffError(f"{src.name}: PlanarConfiguration 2 (separate planes) is not supported")
        if 322 in t:
            self.tw, self.th = int(t[322][0]), int(t[323][0])
            self.offsets, self.counts = t[324], t[325]
        elif 273 in t:
            rps = int(t.get(278, (self.height,))[0])
            self.tw, self.th = self.width, min(rps, self.height)
            self.offsets, self.counts = t[273], t[279]
        else:
            raise TiffError(f"{src.name}: neither tiles nor strips")
        if not (0 < self.width <= MAX_SIDE and 0 < self.height <= MAX_SIDE and 0 < self.tw <= MAX_SIDE
                and 0 < self.th <= MAX_SIDE):
            raise TiffError(f"{src.name}: image {self.width}x{self.height} / chunk {self.tw}x{self.th} out of range")
        if self.tw * self.th * self.spp * max(self.bits // 8, 1) > MAX_CHUNK:
            raise TiffError(f"{src.name}: one tile/strip would decode to more than {MAX_CHUNK >> 20} MiB")
        self.tiles_across = -(-self.width // self.tw)
        self.tiles_down = -(-self.height // self.th)
        nod = t.get(42113)
        self.nodata = None
        if nod is not None:
            try:
                self.nodata = float(bytes(nod).decode("ascii").strip("\0 ").strip())
            except (ValueError, UnicodeDecodeError, TypeError):
                self.nodata = None
        self.scale = t.get(33550)
        self.tiepoint = t.get(33922)
        self.geokeys = self._geokeys(t.get(34735))

    # --- IFD parsing ---------------------------------------------------------------------------------------------

    def _bytes(self, off, n):
        if off + n <= len(self._head):
            return self._head[off:off + n]
        return self.src.read(off, n)

    def _ifd(self, off):
        cnt = struct.unpack(self.bo + "H", self._bytes(off, 2))[0]
        raw = self._bytes(off + 2, cnt * 12)
        if len(raw) < cnt * 12:
            raise TiffError(f"{self.src.name}: IFD cut short")
        tags = {}
        for i in range(cnt):
            e = raw[i * 12:(i + 1) * 12]
            tag, typ, n = struct.unpack(self.bo + "HHI", e[:8])
            size = TYPE_SIZE.get(typ)
            if size is None:
                continue
            total = size * n
            data = e[8:8 + total] if total <= 4 else self._bytes(struct.unpack(self.bo + "I", e[8:12])[0], total)
            if typ in (1, 2, 7):
                tags[tag] = tuple(data[:n]) if typ != 2 else data[:n]
            elif typ in (5, 10):
                vals = struct.unpack(self.bo + TYPE_FMT[typ][0] * (2 * n), data[:total])
                tags[tag] = tuple(vals[k] / vals[k + 1] if vals[k + 1] else 0.0 for k in range(0, len(vals), 2))
            else:
                tags[tag] = struct.unpack(self.bo + TYPE_FMT[typ] * n, data[:total])
        return tags

    @staticmethod
    def _geokeys(keys):
        out = {}
        if not keys or len(keys) < 4:
            return out
        n = int(keys[3])
        for k in range(n):
            kid, loc, cnt, val = keys[4 + 4 * k: 8 + 4 * k]
            if loc == 0:
                out[int(kid)] = int(val)
        return out

    # --- geo-referencing -----------------------------------------------------------------------------------------

    @property
    def epsg(self):
        return self.geokeys.get(3072) or self.geokeys.get(2048)

    @property
    def pixel_is_point(self):
        return self.geokeys.get(1025) == 2

    def centre_transform(self):
        """(x of the centre of pixel column 0, y of the centre of row 0, dx, dy) with y decreasing downwards (dy > 0)."""
        if not self.scale or not self.tiepoint:
            raise TiffError(f"{self.src.name}: no ModelPixelScale/ModelTiepoint (not a GeoTIFF)")
        sx, sy = float(self.scale[0]), float(self.scale[1])
        i, j, _k, x, y = [float(v) for v in self.tiepoint[:5]]
        half = 0.0 if self.pixel_is_point else 0.5
        return x + (half - i) * sx, y - (half - j) * sy, sx, sy

    def pixel_of(self, x, y):
        """Fractional (col, row) of a map coordinate; integers are pixel centres."""
        x0, y0, dx, dy = self.centre_transform()
        return (np.asarray(x) - x0) / dx, (y0 - np.asarray(y)) / dy

    # --- pixels -------------------------------------------------------------------------------------------------

    def chunks_for_window(self, col0, row0, w, h):
        """Indices of the tiles/strips a window touches (clipped to the image)."""
        c0, r0 = max(col0, 0), max(row0, 0)
        c1, r1 = min(col0 + w, self.width), min(row0 + h, self.height)
        if c1 <= c0 or r1 <= r0:
            return []
        return [tr * self.tiles_across + tc for tr in range(r0 // self.th, (r1 - 1) // self.th + 1)
                for tc in range(c0 // self.tw, (c1 - 1) // self.tw + 1)]

    def bytes_for_window(self, col0, row0, w, h):
        """Exact compressed bytes the window needs (plan --probe)."""
        return sum(int(self.counts[k]) for k in self.chunks_for_window(col0, row0, w, h))

    def _decode(self, raw, rows):
        bps = self.bits // 8
        need = rows * self.tw * self.spp * bps
        if self.compression in (8, 32946):
            try:
                raw = zlib.decompressobj().decompress(raw, need)       # bounded: no decompression bomb
            except zlib.error as e:
                raise TiffError(f"{self.src.name}: deflate error ({e})")
        elif self.compression == 5:
            raw = lzw_decode(raw, need)
        if len(raw) < need:
            raw = raw + b"\0" * (need - len(raw))
        buf = np.frombuffer(raw[:need], np.uint8).reshape(rows, self.tw * self.spp * bps)
        if self.predictor == 3:
            acc = np.cumsum(buf.reshape(rows, -1, self.spp).astype(np.uint32), axis=1, dtype=np.uint32)
            acc = (acc & 0xFF).astype(np.uint8).reshape(rows, -1)
            planes = acc.reshape(rows, bps, self.tw * self.spp)            # byte planes, most significant first
            be = np.ascontiguousarray(planes.transpose(0, 2, 1)).reshape(rows, -1)
            arr = be.view(np.dtype(">" + self.dtype.str[1:])).astype(self.dtype.newbyteorder("="))
            return arr.reshape(rows, self.tw, self.spp)
        arr = buf.view(self.dtype).reshape(rows, self.tw, self.spp)
        if self.predictor == 2:
            if self.dtype.kind == "f":
                raise TiffError(f"{self.src.name}: predictor 2 on floats is not supported")
            arr = np.cumsum(arr.astype(np.int64), axis=1).astype(self.dtype)  # wraps like the encoder's differences
        return arr.astype(self.dtype.newbyteorder("="))

    def read_window(self, col0, row0, w, h, fill=None):
        """ndarray (h, w) or (h, w, spp) of the window; pixels outside the image get `fill` (default: nodata or 0)."""
        fill = (self.nodata if self.nodata is not None else 0) if fill is None else fill
        out_dtype = self.dtype.newbyteorder("=")
        out = np.full((h, w, self.spp), fill, dtype=out_dtype)
        for k in self.chunks_for_window(col0, row0, w, h):
            tr, tc = divmod(k, self.tiles_across)
            ra, ca = tr * self.th, tc * self.tw
            rows = self.th if 322 in self.tags else min(self.th, self.height - ra)
            if not 0 <= int(self.counts[k]) <= MAX_CHUNK:
                raise TiffError(f"{self.src.name}: chunk {k} claims {int(self.counts[k])} bytes (> {MAX_CHUNK >> 20} MiB)")
            raw = self.src.read(int(self.offsets[k]), int(self.counts[k]))
            a = self._decode(raw, rows)
            rr0, rr1 = max(row0, ra), min(row0 + h, ra + rows, self.height)
            cc0, cc1 = max(col0, ca), min(col0 + w, ca + self.tw, self.width)
            out[rr0 - row0:rr1 - row0, cc0 - col0:cc1 - col0] = a[rr0 - ra:rr1 - ra, cc0 - ca:cc1 - ca]
        return out[..., 0] if self.spp == 1 else out


def window_for_bounds(tif, xmin, ymin, xmax, ymax, pad=2):
    """(col0, row0, w, h) of the pixels covering map bounds, padded by `pad` pixels (for bicubic sampling)."""
    c_a, r_a = tif.pixel_of(xmin, ymax)
    c_b, r_b = tif.pixel_of(xmax, ymin)
    col0, row0 = int(math.floor(min(c_a, c_b))) - pad, int(math.floor(min(r_a, r_b))) - pad
    col1, row1 = int(math.ceil(max(c_a, c_b))) + pad + 1, int(math.ceil(max(r_a, r_b))) + pad + 1
    return col0, row0, col1 - col0, row1 - row0
