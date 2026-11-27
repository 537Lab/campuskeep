#!/usr/bin/env node
// SVG is the design source. Requires sharp (set NODE_PATH if using a bundled runtime).
const fs = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const {execFileSync} = require('node:child_process');
const sharp = require('sharp');
const root = path.resolve(__dirname, '..');
async function main() {
  const source = path.join(root, 'macos/Assets/CampusKeep.svg');
  const temporary = await fs.mkdtemp(path.join(os.tmpdir(), 'campuskeep-icons-'));
  try {
    const iconset = path.join(temporary, 'CampusKeep.iconset');
    await fs.mkdir(iconset);
    for (const size of [16, 32, 128, 256, 512]) {
      for (const scale of [1, 2]) {
        const name = `icon_${size}x${size}${scale === 2 ? '@2x' : ''}.png`;
        await sharp(source, {density: 192}).resize(size * scale, size * scale).png().toFile(path.join(iconset, name));
      }
    }
    await sharp(source, {density: 192}).resize(1024, 1024).png().toFile(path.join(root, 'macos/Assets/CampusKeep.png'));
    await fs.copyFile(source, path.join(root, 'src/web/favicon.svg'));
    await sharp(source, {density: 192}).resize(64, 64).png().toFile(path.join(root, 'src/web/favicon.png'));
    execFileSync('/usr/bin/iconutil', ['-c', 'icns', iconset, '-o', path.join(root, 'macos/Assets/CampusKeep.icns')], {stdio: 'inherit'});
  } finally {
    await fs.rm(temporary, {recursive: true, force: true});
  }
}
main().catch(error => { console.error(error.message); process.exitCode = 1; });
