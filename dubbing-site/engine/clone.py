"""ক্লোন ভয়েস: Edge এর সাধারণ ভয়েসকে স্যাম্পলের ভয়েসে বদলায় (Seed-VC)।
স্যাম্পল ফাইল নোটবুক সেটআপের সময় সাইট থেকে এসে VOICE_DIR এ থাকে।
Seed-VC প্রথমবার দরকার হলে নিজে ইন্সটল হয় (৪–৫ মিনিট), না লাগলে কিছুই হয় না।
"""
import json
import os
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
VOICE_DIR = os.environ.get("VOICE_DIR", os.path.join(HERE, "voices"))
SEEDVC_DIR = os.environ.get("SEEDVC_DIR", "/content/seed-vc")
BASE_VOICE = {"M": "bn-BD-PradeepNeural", "F": "bn-BD-NabanitaNeural"}
PREFIX = "bn-clone-"
PIP = ["librosa", "scipy", "soundfile", "munch", "einops", "pydub", "hydra-core", "pyyaml",
       "huggingface-hub>=0.28.1", "transformers==4.46.3", "descript-audio-codec"]

_LOCK = threading.Lock()
_proc = None
ERRORS = []          # ক্লোন ব্যর্থ হলে কারণ এখানে জমে, শেষে সাইটে দেখানো হয়
LOG = os.environ.get('CLONE_LOG', '/tmp/clone_worker.log')


def manifest():
    try:
        with open(os.path.join(VOICE_DIR, "manifest.json"), encoding="utf-8") as f:
            return {v["id"]: v for v in json.load(f)
                    if os.path.exists(os.path.join(VOICE_DIR, v["id"] + ".mp3"))}
    except Exception:  # noqa: BLE001
        return {}


def is_clone(voice):
    return bool(voice) and str(voice).startswith(PREFIX)


def register(voices):
    """VOICES ডিকশনারিতে ক্লোন ভয়েসগুলো যোগ করে (বাংলার নিচে দেখাবে)।"""
    for vid, v in manifest().items():
        voices.setdefault(vid, v["label"])


def used(options):
    vs = [options.get("voice")] + list((options.get("voice_map") or {}).values())
    return [v for v in vs if is_clone(v)]


def ensure_ready(progress):
    """Seed-VC ইন্সটল না থাকলে ইন্সটল করে। সফল হলে True।"""
    if os.path.exists(os.path.join(SEEDVC_DIR, ".ready")):
        return True
    try:
        progress(2, "ক্লোন ভয়েসের মডেল প্রস্তুত হচ্ছে (প্রথমবার ৪–৫ মিনিট লাগে)")
        if not os.path.isdir(SEEDVC_DIR):
            subprocess.run(["git", "clone", "-q", "https://github.com/Plachtaa/seed-vc", SEEDVC_DIR],
                           check=True, timeout=300)
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", *PIP], check=True, timeout=1500)
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "protobuf==6.33.5"], check=True, timeout=300)
        open(os.path.join(SEEDVC_DIR, ".ready"), "w").write("ok")
        return True
    except Exception as e:  # noqa: BLE001
        ERRORS.append("ইন্সটল: " + str(e)[-160:])
        return False


def _worker():
    global _proc
    if _proc and _proc.poll() is None:
        return _proc
    env = dict(os.environ, USE_TF="0", USE_FLAX="0")
    _proc = subprocess.Popen(
        [sys.executable, os.path.join(HERE, "clone_worker.py"), SEEDVC_DIR],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(LOG, 'w'), text=True, env=env)
    first = _proc.stdout.readline()
    if not first or '"ready"' not in first:
        _proc = None
        tail = ""
        try:
            tail = open(LOG, encoding="utf-8", errors="replace").read()[-300:]
        except OSError:
            pass
        raise RuntimeError("ক্লোন মডেল চালু হয়নি: " + tail)
    return _proc


def convert(src_wav, voice_id, out_wav):
    """src_wav কে voice_id এর ভয়েসে বদলে out_wav এ লেখে। ব্যর্থ হলে Exception।"""
    ref = os.path.join(VOICE_DIR, voice_id + ".mp3")
    with _LOCK:
        p = _worker()
        p.stdin.write(json.dumps({"src": src_wav, "ref": ref, "out": out_wav}) + "\n")
        p.stdin.flush()
        import select
        ready, _, _ = select.select([p.stdout], [], [], 240)   # ২৪০ সেকেন্ডে সাড়া না এলে আটকে গেছে ধরা হয়
        if ready:
            line = p.stdout.readline()
        else:
            line = ""
            p.kill()
    r = json.loads(line) if line else {"error": "ক্লোন প্রসেস বন্ধ হয়ে গেছে"}
    if not r.get("ok"):
        raise RuntimeError(r.get("error") or "ক্লোন ব্যর্থ")


def base_voice(voice_id):
    g = (manifest().get(voice_id) or {}).get("gender", "M")
    return BASE_VOICE.get(g, BASE_VOICE["M"])
