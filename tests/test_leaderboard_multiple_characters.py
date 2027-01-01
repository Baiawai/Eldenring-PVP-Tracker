"""Public leaderboard renderers retain distinct characters on one Steam account."""
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEBSITE = ROOT.parent / 'Eldenring-PVP-WebSite'


class LeaderboardCharacterRenderingTests(unittest.TestCase):
    def render(self, source, kind):
        node = shutil.which('node')
        if not node:
            self.skipTest('Node is not installed')
        if not source.is_file():
            self.skipTest('The optional website checkout is not present')
        # Run the actual row-mapping expression from each frontend with the
        # same shape as the public API response; no browser or network needed.
        script = r'''
const fs = require('fs'), vm = require('vm');
const source = fs.readFileSync(process.argv[2], 'utf8');
const match = source.match(/const rows = result\.entries\.map\(entry => \{[\s\S]*?\n\s*\}\);/);
if (!match) throw Error('Leaderboard renderer not found');
const safeName = source.match(/const safeSteamName = value => \{[\s\S]*?\n\s*\};/);
if (process.argv[3] === 'site' && !safeName) throw Error('Steam name sanitizer not found');
const players = new Map(), nextPlayers = new Map();
function $(tag) {
  let text = '', attrs = {};
  return {text(value) { text = String(value); return this; },
    attr(key, value) { if (typeof key === 'object') Object.assign(attrs, key); else attrs[key] = value; return this; },
    append() { return this; }, html() { return text; },
    prop(key) { if (key !== 'outerHTML') throw Error('unexpected property'); return tag + text; }};
}
const result = {entries:[
  {rank:1,name:'Archer',level:45,score:5,steam_id:'76561198000000001',stats:{victory:7,defeat:1,egality:0,combats:8}},
  {rank:2,name:'Mage',level:120,score:4,steam_id:'76561198000000001',stats:{victory:2,defeat:0,egality:1,combats:3}}
]};
const context = {result, players, nextPlayers, $, mode:'Arena',
  validAvatar: () => false, languageFlag: () => '-', escapeCell: value => String(value),
  t: (key, fallback) => fallback};
if (process.argv[3] === 'tracker') {
  context.document = {documentElement: {lang: 'en'}};
  const rates = source.match(/^  function (?:outcomeCounts|outcomeTotal|playerWinRate|formatWinRate)\([\s\S]*?^  \}/gm);
  if (rates?.length !== 4) throw Error('Win rate helpers not found');
  vm.runInNewContext(rates.join('\n'), context);
}
vm.runInNewContext((safeName ? safeName[0] + '\n' : '') + match[0].replace('const rows =', 'globalThis.rows ='), context);
if (context.rows.length !== 2 || context.rows[0][0] !== 1 || context.rows[1][0] !== 2 ||
    !context.rows[0][2].includes('Archer') || !context.rows[1][2].includes('Mage') ||
    context.rows[0][6] !== '7' || context.rows[1][6] !== '2') throw Error('characters mixed or missing');
const map = process.argv[3] === 'site' ? nextPlayers : players;
if (map.get(1).name !== 'Archer' || map.get(2).name !== 'Mage') throw Error('detail selection mixed');
if (process.argv[3] === 'tracker' && (context.rows[0][9] !== '87.5 %' || context.rows[1][9] !== '66.67 %'))
  throw Error('win rates mixed or missing');
'''
        result = subprocess.run([node, '-', str(source), kind], input=script, text=True,
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_tracker_renders_two_characters_from_the_same_account(self):
        self.render(ROOT / 'static' / 'online-leaderboard.js', 'tracker')

    def test_website_renders_two_characters_from_the_same_account(self):
        self.render(WEBSITE / 'public' / 'assets' / 'leaderboard.js', 'site')


if __name__ == '__main__':
    unittest.main()
