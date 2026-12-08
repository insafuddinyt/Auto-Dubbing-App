"""Seed-VC কে আলাদা প্রসেসে চালায় (মডেল একবারই লোড হয়)।
ইনপুট: stdin এ প্রতি লাইনে JSON {"src","ref","out"}; আউটপুট: stdout এ JSON {"ok":true} বা {"error":"..."}।
"""
import argparse
import glob
import json
import os
import shutil
import sys
import tempfile

os.environ.setdefault("USE_TF", "0")        # TensorFlow দরকার নেই, protobuf ঝামেলা এড়ায়
os.environ.setdefault("USE_FLAX", "0")
REAL_OUT = sys.stdout
sys.stdout = sys.stderr                     # মডেলের নানা প্রিন্ট যেন প্রোটোকল নষ্ট না করে


def reply(obj):
    REAL_OUT.write(json.dumps(obj) + "\n")
    REAL_OUT.flush()


seed_dir = sys.argv[1]
os.chdir(seed_dir)
sys.path.insert(0, seed_dir)
import inference  # noqa: E402

_cache = {}
_orig = inference.load_models


def _memo(args):
    if "m" not in _cache:
        _cache["m"] = _orig(args)
    return _cache["m"]


inference.load_models = _memo
reply({"ready": True})

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
        outdir = tempfile.mkdtemp(prefix="vc_")
        args = argparse.Namespace(
            source=req["src"], target=req["ref"], output=outdir, diffusion_steps=int(os.environ.get('CLONE_STEPS', '40')),
            length_adjust=1.0, inference_cfg_rate=0.7, f0_condition=False, auto_f0_adjust=False,
            semi_tone_shift=0, checkpoint=None, config=None, fp16=True)
        inference.main(args)
        files = glob.glob(os.path.join(outdir, "*.wav"))
        if not files:
            raise RuntimeError("আউটপুট তৈরি হয়নি")
        shutil.move(files[0], req["out"])
        shutil.rmtree(outdir, ignore_errors=True)
        reply({"ok": True})
    except Exception as e:  # noqa: BLE001
        reply({"error": str(e)[:300]})
