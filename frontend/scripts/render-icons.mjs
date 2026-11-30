import { deflateSync } from 'node:zlib'
import { mkdirSync, writeFileSync } from 'node:fs'
import path from 'node:path'

const output = path.resolve(import.meta.dirname, '../public/icons')
mkdirSync(output, { recursive: true })

const crcTable = Array.from({ length: 256 }, (_, value) => {
  let crc = value
  for (let bit = 0; bit < 8; bit++) crc = crc & 1 ? 0xedb88320 ^ (crc >>> 1) : crc >>> 1
  return crc >>> 0
})

function crc32(data) {
  let crc = 0xffffffff
  for (const byte of data) crc = crcTable[(crc ^ byte) & 255] ^ (crc >>> 8)
  return (crc ^ 0xffffffff) >>> 0
}

function chunk(type, data) {
  const name = Buffer.from(type)
  const size = Buffer.alloc(4)
  size.writeUInt32BE(data.length)
  const checksum = Buffer.alloc(4)
  checksum.writeUInt32BE(crc32(Buffer.concat([name, data])))
  return Buffer.concat([size, name, data, checksum])
}

const distanceToSegment = (x, y, [ax, ay], [bx, by]) => {
  const dx = bx - ax
  const dy = by - ay
  const t = Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)))
  return Math.hypot(x - (ax + t * dx), y - (ay + t * dy))
}

function sample(px, py, maskable) {
  let color = maskable ? [98, 84, 232, 255] : [0, 0, 0, 0]
  let x = px
  let y = py
  if (maskable) {
    x = (x - 8) / 0.75
    y = (y - 8) / 0.75
  }

  const cx = Math.max(21, Math.min(x, 43))
  const cy = Math.max(21, Math.min(y, 43))
  if (Math.hypot(x - cx, y - cy) <= 17) {
    const t = Math.max(0, Math.min(1, (x + y - 13) / 102))
    color = [
      Math.round(129 + (74 - 129) * t),
      Math.round(116 + (59 - 116) * t),
      Math.round(255 + (204 - 255) * t),
      255,
    ]
  }

  const pulse = [
    [15, 34],
    [23, 34],
    [27.2, 23],
    [34.3, 46],
    [40, 31],
    [49, 31],
  ]
  if (pulse.slice(1).some((point, index) => distanceToSegment(x, y, pulse[index], point) <= 2.5))
    color = [255, 255, 255, 255]
  const dot = Math.hypot(x - 48.5, y - 18)
  if (dot <= 6.75) color = [255, 255, 255, 255]
  if (dot <= 5.5) color = [114, 229, 181, 255]
  return color
}

function render(name, size, maskable = false) {
  const scale = size / 64
  const rows = Buffer.alloc((size * 4 + 1) * size)
  for (let y = 0; y < size; y++) {
    rows[y * (size * 4 + 1)] = 0
    for (let x = 0; x < size; x++) {
      const accum = [0, 0, 0, 0]
      for (const oy of [0.25, 0.75])
        for (const ox of [0.25, 0.75]) {
          const rgba = sample((x + ox) / scale, (y + oy) / scale, maskable)
          for (let channel = 0; channel < 4; channel++) accum[channel] += rgba[channel]
        }
      const offset = y * (size * 4 + 1) + 1 + x * 4
      for (let channel = 0; channel < 4; channel++) rows[offset + channel] = Math.round(accum[channel] / 4)
    }
  }
  const header = Buffer.alloc(13)
  header.writeUInt32BE(size, 0)
  header.writeUInt32BE(size, 4)
  header.set([8, 6, 0, 0, 0], 8)
  const png = Buffer.concat([
    Buffer.from('\x89PNG\r\n\x1a\n', 'binary'),
    chunk('IHDR', header),
    chunk('IDAT', deflateSync(rows, { level: 9 })),
    chunk('IEND', Buffer.alloc(0)),
  ])
  writeFileSync(path.join(output, name), png)
}

render('icon-192.png', 192)
render('icon-512.png', 512)
render('icon-maskable-512.png', 512, true)
render('badge-96.png', 96)
