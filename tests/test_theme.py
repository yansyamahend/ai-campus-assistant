from pathlib import Path
import subprocess

import pytest

from test_ai_rendering import NODE


@pytest.mark.skipif(not NODE, reason="Node required for the theme controls")
def test_theme_is_optional_persistent_and_allowlisted():
    source = Path(__file__).resolve().parents[1] / "app/static/theme.js"
    harness = r"""
      const assert = require("node:assert/strict");
      const fs = require("node:fs");
      const vm = require("node:vm");
      const script = fs.readFileSync(process.argv[1], "utf8");
      const data = new Map();
      function open(blocked = false) {
        const events = {};
        const dataset = {};
        const picker = {hidden:true, addEventListener: (k,f) => events[k]=f};
        const storage = {
          getItem(k) { if (blocked) throw Error(); return data.get(k); },
          setItem(k,v) { if (blocked) throw Error(); data.set(k,v); },
        };
        vm.runInNewContext(script, {
          document:{documentElement:{dataset}, getElementById:() => picker},
          localStorage:storage, window:{addEventListener:(k,f) => events[k]=f},
        });
        return {picker, dataset, events, choose(v) { picker.value=v; events.change(); }};
      }
      const a = open();
      assert.equal(a.picker.hidden, false);
      assert.equal(a.picker.value,"system");
      assert.equal(a.dataset.theme,undefined);
      assert.equal(data.size,0);
      a.choose("dark");
      const b = open();
      assert.equal(b.dataset.theme,"dark");
      b.choose("light");
      a.events.storage({key:"campus-theme"});
      assert.equal(a.dataset.theme,"light");
      b.choose("system");
      assert.equal(b.dataset.theme,undefined);
      data.set("campus-theme","untrusted");
      assert.equal(open().picker.value,"system");
      const denied = open(true);
      denied.choose("dark");
      assert.equal(denied.dataset.theme,"dark");
      assert.deepEqual([...data.keys()],["campus-theme"]);
    """
    subprocess.run([NODE, "-e", harness, str(source)], check=True)
