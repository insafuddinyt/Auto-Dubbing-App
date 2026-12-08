"""
ডাবিং ইঞ্জিন (এই ফাইলটাই আপনার "আসল কোড" বসানোর জায়গা)।

server.py শুধু process() ফাংশনটা ডাকে। আপনার নিজের ডাবিং কোড চাইলে
শুধু synthesize() ফাংশনটা বদলে দিন। বাকি সব (টেক্সট ভাগ করা, জোড়া লাগানো,
মিউজিকের সাথে মিক্স) যেমন আছে তেমন থাকবে।

ইনপুট : bangla.txt (বাংলা অনুবাদ/স্ক্রিপ্ট) + music.mp3
আউটপুট: final_audio.mp3
"""
import asyncio
import json
import os
import re
import subprocess
import tempfile
import time

# ---------------------------------------------------------------------------
# সেটিংস
# ---------------------------------------------------------------------------
DEFAULT_VOICE = "bn-BD-NabanitaNeural"
VOICES = {
    "bn-BD-NabanitaNeural": "নবনীতা (বাংলাদেশ, মহিলা)",
    "bn-BD-PradeepNeural": "প্রদীপ (বাংলাদেশ, পুরুষ)",
    "bn-IN-TanishaaNeural": "তানিশা (ভারত, মহিলা)",
    "bn-IN-BashkarNeural": "ভাস্কর (ভারত, পুরুষ)",
    "de-DE-KatjaNeural": "Katja (Germany, Female)",
    "de-DE-AmalaNeural": "Amala (Germany, Female)",
    "de-DE-ConradNeural": "Conrad (Germany, Male)",
    "de-DE-KillianNeural": "Killian (Germany, Male)",
    "it-IT-ElsaNeural": "Elsa (Italy, Female)",
    "it-IT-IsabellaNeural": "Isabella (Italy, Female)",
    "it-IT-DiegoNeural": "Diego (Italy, Male)",
    "pl-PL-ZofiaNeural": "Zofia (Poland, Female)",
    "pl-PL-MarekNeural": "Marek (Poland, Male)",
    "fr-FR-DeniseNeural": "Denise (France, Female)",
    "fr-FR-EloiseNeural": "Eloise (France, Female)",
    "fr-FR-HenriNeural": "Henri (France, Male)",
    "fr-CA-SylvieNeural": "Sylvie (Canada, Female)",
    "fr-CA-JeanNeural": "Jean (Canada, Male)",
    "fil-PH-BlessicaNeural": "Blessica (Philippines, Female)",
    "fil-PH-AngeloNeural": "Angelo (Philippines, Male)",
    "ar-SA-ZariyahNeural": "Zariyah (Saudi Arabia, Female)",
    "ar-SA-HamedNeural": "Hamed (Saudi Arabia, Male)",
    "ar-EG-SalmaNeural": "Salma (Egypt, Female)",
    "ar-EG-ShakirNeural": "Shakir (Egypt, Male)",
}
MAX_CHUNK_CHARS = 900   # একবারে এর বেশি অক্ষর TTS এ পাঠানো হবে না
TAIL_SECONDS = 3        # ভয়েস শেষের পর মিউজিক আরও কতক্ষণ বাজবে


try:
    import clone
    clone.register(VOICES)
except Exception:  # noqa: BLE001
    clone = None


class DubError(Exception):
    """ইউজারকে দেখানোর মতো পরিষ্কার এরর।"""


# ---------------------------------------------------------------------------
# ধাপ ১: টেক্সটকে ছোট ছোট অংশে ভাগ করা
# ---------------------------------------------------------------------------
_D = "0-9\u09e6-\u09ef"          # ইংরেজি ও বাংলা অঙ্ক
_T = rf"[{_D}]{{1,3}}(?:[:.][{_D}]{{1,3}}){{1,2}}(?:[,.][{_D}]{{1,3}})?"   # 0:12, 00:01:23, 00:01:23,500


def clean_text(text):
    """টাইমস্ট্যাম্প, SRT নম্বর, স্পিকার লেবেল ইত্যাদি বাদ দেয় যেন ভয়েস ওগুলো না পড়ে।"""
    text = text.replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n")
    # SRT রেঞ্জ: 00:00:01,000 --> 00:00:04,000
    text = re.sub(rf"{_T}\s*(?:-->|->|–|—|-|to)\s*{_T}", " ", text)
    # বন্ধনীতে টাইমস্ট্যাম্প: [00:12]  (0:12)  {{00:12}}  <00:12>
    text = re.sub(rf"[\[\(\{{<]\s*{_T}\s*(?:(?:-|–|—|->|-->)\s*{_T}\s*)?[\]\)\}}>]", " ", text)
    # লাইনের শুরুতে খোলা টাইমস্ট্যাম্প: 00:12  অথবা  00:12 -
    text = re.sub(rf"(?m)^\s*{_T}\s*[-–—:|]?\s*", "", text)
    # SRT এর শুধু-সংখ্যার লাইন (1, 2, 3 ...)
    text = re.sub(rf"(?m)^\s*[{_D}]+\s*$", "", text)
    text = re.sub(r"(?m)^(\s*)\[[MFNmfn]\d{0,2}\]\s*", r"\1", text)   # বক্তার ট্যাগ [M1] [F1] [N]
    # স্পিকার লেবেল: "Speaker 1:" / "বক্তা:" / "Narrator:"
    text = re.sub(r"(?mi)^\s*(?:speaker\s*\d*|narrator|narrateur|narrador|বক্তা|ভয়েস|المعلق|الراوي)\s*:\s*", "", text)
    return text


def split_text(text, limit=MAX_CHUNK_CHARS):
    text = clean_text(text)
    # বাক্যের শেষে (। . ? ! ॥ নতুন লাইন) ভাঙা
    parts = re.split(r"(?<=[।?!.॥؟…])\s+|\n+", text)
    parts = [p.strip() for p in parts if p and p.strip()]

    chunks, cur = [], ""
    for p in parts:
        # একটা বাক্যই যদি লিমিটের চেয়ে বড় হয়, কমা/স্পেসে ভাঙি
        while len(p) > limit:
            cut = max(p.rfind(",", 0, limit), p.rfind("،", 0, limit), p.rfind("؛", 0, limit), p.rfind(" ", 0, limit))
            if cut <= 0:
                cut = limit
            chunks.append(p[:cut].strip())
            p = p[cut:].strip(" ,،")
        if len(cur) + len(p) + 1 <= limit:
            cur = (cur + " " + p).strip()
        else:
            if cur:
                chunks.append(cur)
            cur = p
    if cur:
        chunks.append(cur)
    return [c for c in chunks if c]


# ---------------------------------------------------------------------------
# ধাপ ২: বাংলা টেক্সট থেকে ভয়েস  <<<  আপনার নিজের কোড এখানে বসান  >>>
# ---------------------------------------------------------------------------
def _apply_clone(mp3_path, voice_id, options):
    """mp3_path এর ভয়েসকে ক্লোন ভয়েসে বদলে একই জায়গায় mp3 রাখে। ব্যর্থ হলে সাধারণ ভয়েসই থাকে।"""
    wav_in, wav_out = mp3_path + ".in.wav", mp3_path + ".out.wav"
    try:
        _run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp3_path, "-ar", "22050", "-ac", "1", wav_in])
        clone.convert(wav_in, voice_id, wav_out)
        tmp = mp3_path + ".new.mp3"
        from pydub import AudioSegment
        seg = AudioSegment.from_file(wav_out)
        if seg.dBFS > -60:   # সব ক্লোন ভয়েসের আওয়াজ সমান রাখা (গড় -20 dB, শিখর -2 dB এর নিচে)
            gain = max(-12.0, min(12.0, -20.0 - seg.dBFS))
            if seg.max_dBFS + gain > -2.0:
                gain = -2.0 - seg.max_dBFS
            seg = seg.apply_gain(gain)
        seg.export(tmp, format="mp3", bitrate="192k")
        os.replace(tmp, mp3_path)
    except Exception as e:  # noqa: BLE001
        clone.ERRORS.append(str(e)[-200:])
    finally:
        for f in (wav_in, wav_out):
            try:
                os.remove(f)
            except OSError:
                pass


def synthesize(text, out_path, options):
    """একটা টেক্সট অংশ থেকে একটা অডিও ফাইল (out_path, mp3) বানাবে।

    এখন এখানে Microsoft Edge TTS (edge-tts) আছে, বাংলা সাপোর্ট করে।
    নিজের ডাবিং/TTS কোড ব্যবহার করতে চাইলে এই ফাংশনের ভেতরটা বদলান।
    শুধু শর্ত: শেষে out_path এ একটা অডিও ফাইল লিখতে হবে।
    """
    import edge_tts  # দেরিতে ইমপোর্ট, যাতে ইনস্টল না থাকলে বাকি অংশ চলে

    voice = options.get("voice") or DEFAULT_VOICE
    rate = options.get("rate") or "+0%"
    cloned = None
    if clone and clone.is_clone(voice):
        if options.get("clone_ok"):
            cloned, voice = voice, clone.base_voice(voice)   # আগে সাধারণ ভয়েসে বানিয়ে পরে ক্লোন করা হবে
        else:
            voice = clone.base_voice(voice)

    async def _run():
        await edge_tts.Communicate(text, voice, rate=rate).save(out_path)

    last = None
    for _ in range(4):  # নেটওয়ার্কের ছোটখাটো সমস্যায় আবার চেষ্টা
        try:
            asyncio.run(asyncio.wait_for(_run(), 60))   # সার্ভিস আটকে গেলে ৬০ সেকেন্ড পরে ছেড়ে আবার চেষ্টা
            if os.path.exists(out_path) and os.path.getsize(out_path) > 0:
                if cloned:
                    _apply_clone(out_path, cloned, options)
                return
        except BaseException as e:  # noqa: BLE001
            if isinstance(e, KeyboardInterrupt):
                raise
            last = e or 'সময় শেষ'
            time.sleep(1.5)
    raise DubError(f"ভয়েস বানানো যায়নি: {last}")


# ---------------------------------------------------------------------------
# ffmpeg সাহায্যকারী
# ---------------------------------------------------------------------------
def _run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise DubError("ffmpeg এ সমস্যা: " + (r.stderr or "")[-400:])
    return r.stdout


def _duration(path):
    out = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "json", path])
    try:
        return float(json.loads(out)["format"]["duration"])
    except Exception as e:  # noqa: BLE001
        raise DubError(f"অডিওর দৈর্ঘ্য পড়া যায়নি: {path}") from e


def _concat(files, out_path):
    """একাধিক অডিও ফাইল এক ফাইলে জোড়া (একই মানে এনকোড করে)।"""
    with tempfile.TemporaryDirectory() as td:
        lst = os.path.join(td, "list.txt")
        with open(lst, "w", encoding="utf-8") as f:
            for p in files:
                f.write("file '" + p.replace("'", "'\\''") + "'\n")
        _run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
              "-i", lst, "-ar", "44100", "-ac", "2", "-c:a", "libmp3lame",
              "-q:a", "2", out_path])


# ---------------------------------------------------------------------------
# ধাপ ৩: ভয়েস + মিউজিক মিক্স
# ---------------------------------------------------------------------------
def mix(voice_path, music_path, out_path, music_db=-14.0):
    """মিউজিক ভয়েসের নিচে থাকবে (ভয়েস চললে নিজে থেকে আরও নামবে),
    ভয়েসের দৈর্ঘ্যের সাথে মিলিয়ে কাটা/লুপ হবে, শেষে ফেড আউট।"""
    vdur = _duration(voice_path)
    total = vdur + TAIL_SECONDS
    fade_start = max(total - TAIL_SECONDS, 0)
    fg = (
        f"[0:a]apad=pad_dur={TAIL_SECONDS},asplit=2[vsc][vmix];"
        f"[1:a]volume={music_db}dB,afade=t=in:st=0:d=2[m];"
        "[m][vsc]sidechaincompress=threshold=0.02:ratio=6:attack=20:release=500[duck];"
        "[vmix][duck]amix=inputs=2:duration=first:normalize=0,"
        f"afade=t=out:st={fade_start:.2f}:d={TAIL_SECONDS}[out]"
    )
    _run(["ffmpeg", "-y", "-loglevel", "error",
          "-i", voice_path, "-stream_loop", "-1", "-i", music_path,
          "-filter_complex", fg, "-map", "[out]", "-t", f"{total:.2f}",
          "-ar", "44100", "-ac", "2", "-c:a", "libmp3lame", "-q:a", "2", out_path])


# ---------------------------------------------------------------------------
# টাইমস্ট্যাম্পওয়ালা মোড: [00:12] লাইন ঠিক ওই সেকেন্ডেই বসবে 
# ---------------------------------------------------------------------------
CUE_RE = re.compile(r"^\s*\[(\d+):(\d+)(?::(\d+))?(?:[,.](\d{1,3}))?\]\s*(?:\[([MFNmfn]\d{0,2})\]\s*)?(.+)$")
DUCK_DROP = -10      # কথার সময় মিউজিক আরও কত ডেসিবেল কমবে
MAX_SPEEDUP = 1.5    # বড় লাইন সর্বোচ্চ এতগুণ দ্রুত করা হবে
MERGE_MAX_GAP = 4000     # একই বক্তার এত মিলিসেকেন্ডের মধ্যের ভাঙা টুকরো জোড়া হবে
MERGE_MAX_CHARS = 240
SENT_END = re.compile(r"[।!?\.…؟][\"'”’»)\]]*\s*$")


def parse_cues(text):
    """[mm:ss], [hh:mm:ss], [hh:mm:ss,mmm] চলে। সময়ের পরে ঐচ্ছিক বক্তার ট্যাগ: [M1] [F2] [N]।
    ফেরত দেয়: (মিলিসেকেন্ড, ট্যাগ বা None, লেখা)"""
    cues = []
    for line in text.replace("\ufeff", "").splitlines():
        m = CUE_RE.match(line.strip())
        if not m:
            continue
        a, b, c, frac, tag, body = m.groups()
        if c is None:                      # mm:ss
            sec = int(a) * 60 + int(b)
        else:                              # hh:mm:ss
            sec = int(a) * 3600 + int(b) * 60 + int(c)
        ms = sec * 1000 + (int((frac or "0").ljust(3, "0")) if frac else 0)
        body = body.strip()
        if body:
            cues.append((ms, tag.upper() if tag else None, body))
    cues.sort(key=lambda x: x[0])
    return cues


def merge_fragments(cues):
    """একই বক্তার ভাঙা বাক্যের টুকরো জোড়া লাগায়, যেন একটা বাক্য একবারেই পড়া হয়।
    আগের লাইন বাক্য শেষ না করলে, সময় কাছাকাছি হলে, পরের লাইন তার সাথে জুড়ে যায়।"""
    out = []
    for ms, tag, text in cues:
        if out:
            pms, ptag, ptext = out[-1]
            if (ptag == tag and not SENT_END.search(ptext.strip())
                    and ms - pms <= MERGE_MAX_GAP and len(ptext) + len(text) <= MERGE_MAX_CHARS):
                out[-1] = (pms, ptag, ptext.strip() + " " + text.strip())
                continue
        out.append((ms, tag, text))
    return out


def process_timed(cues, music_path, out_path, options, progress):
    from pydub import AudioSegment
    from pydub.silence import detect_nonsilent

    try:
        music_vol = float(options.get("music_db", -22))
    except (TypeError, ValueError):
        music_vol = -22.0
    music_vol = max(-40.0, min(0.0, music_vol))

    # স্ক্রিপ্ট মাঝখান (৩০ সেকেন্ডের পরে) থেকে শুরু হলে ফাইলও ওই জায়গা থেকেই শুরু হবে,
    # শুরুর ফাঁকা অংশ বাদ যাবে। সময় আর ভিডিওর কোথায় বসাতে হবে সেটা বার্তায় জানানো হয়।
    cues = merge_fragments(cues)
    offset = cues[0][0] if cues[0][0] >= 30000 else 0
    if offset:
        cues = [(ms - offset, tag, text) for ms, tag, text in cues]
        t = offset // 1000
        options["note"] = "ফাইল ভিডিওর %02d:%02d:%02d থেকে শুরু, এডিটরে ওই সময়ে বসান" % (t // 3600, t % 3600 // 60, t % 60)
    dub = AudioSegment.silent(duration=cues[-1][0] + 14000)   # শেষে একটু বাড়তি জায়গা (গড়িয়ে যাওয়া লাইনের জন্য)
    n = len(cues)
    prev_end = 0
    with tempfile.TemporaryDirectory() as td:
        for i, (start, tag, text) in enumerate(cues):
            progress(5 + int(80 * i / n), f"ভয়েস বানানো হচ্ছে ({i + 1}/{n})")
            end = cues[i + 1][0] if i + 1 < n else start + 6000
            slot = max(end - start - 100, 500)
            raw = os.path.join(td, f"t{i}.mp3")
            fit = os.path.join(td, f"f{i}.mp3")
            opt = dict(options)
            vmap = options.get("voice_map") or {}
            if tag and vmap.get(tag):
                opt["voice"] = vmap[tag]
            synthesize(text, raw, opt)
            seg = AudioSegment.from_file(raw)
            if len(seg) > slot:
                f = min(len(seg) / slot, MAX_SPEEDUP)
                _run(["ffmpeg", "-y", "-loglevel", "error", "-i", raw,
                      "-filter:a", f"atempo={f:.4f}", fit])
                seg = AudioSegment.from_file(fit)
            # আগের লাইন গড়িয়ে এলে এই লাইন সামান্য পরে শুরু হয়, ওপর-নিচ হয় না
            pos = max(start, prev_end + 60)
            dub = dub.overlay(seg, position=pos)
            prev_end = pos + len(seg)

        if not music_path:
            progress(95, "ফাইল তৈরি হচ্ছে")
            dub.export(out_path, format="mp3")
            return
        progress(88, "মিউজিকের সাথে মেশানো হচ্ছে")
        music = AudioSegment.from_file(music_path)
        while len(music) < len(dub):
            music += music
        music = music[:len(dub)] + music_vol

        speech = detect_nonsilent(dub, min_silence_len=400, silence_thresh=-45)
        ducked = AudioSegment.silent(duration=0)
        pos = 0
        for a, b in speech:
            ducked += music[pos:a]
            ducked += (music[a:b] + DUCK_DROP).fade_in(150).fade_out(150)
            pos = b
        ducked += music[pos:]
        dub.overlay(ducked).export(out_path, format="mp3")


# ---------------------------------------------------------------------------
# মূল ফাংশন (server.py এটাই ডাকে)
# ---------------------------------------------------------------------------
def process(text_path, music_path, out_path, options=None, progress=None):
    options = options if options is not None else {}
    try:
        return _process_inner(text_path, music_path, out_path, options, progress)
    finally:
        if clone and clone.ERRORS:
            options["note"] = "ক্লোন ভয়েস কাজ করেনি, সাধারণ ভয়েস ব্যবহার হয়েছে। কারণ: " + clone.ERRORS[-1]


def _process_inner(text_path, music_path, out_path, options=None, progress=None):
    """bangla.txt + music.mp3  ->  final_audio.mp3

    progress(percent:int, message:str) বললে সাইটে প্রগ্রেস দেখা যাবে।
    """
    options = options or {}
    progress = progress or (lambda pct, msg: None)

    with open(text_path, "r", encoding="utf-8-sig", errors="replace") as f:
        text = f.read().strip()
    if not text:
        raise DubError("bangla.txt ফাঁকা।")

    if clone and clone.used(options):
        clone.ERRORS.clear()
        options["clone_ok"] = clone.ensure_ready(progress)

    cues = parse_cues(text)
    if cues:   # টাইমস্ট্যাম্প পাওয়া গেলে ঠিক সময়ে বসানোর মোড
        process_timed(cues, music_path, out_path, options, progress)
        progress(100, "শেষ")
        return out_path

    chunks = split_text(text)
    if not chunks:
        raise DubError("টেক্সট থেকে কিছু পড়া যায়নি।")

    try:
        music_db = float(options.get("music_db", -14))
    except (TypeError, ValueError):
        music_db = -14.0
    music_db = max(-40.0, min(0.0, music_db))

    with tempfile.TemporaryDirectory() as td:
        parts = []
        n = len(chunks)
        for i, ch in enumerate(chunks, 1):
            progress(5 + int(80 * (i - 1) / n), f"ভয়েস বানানো হচ্ছে ({i}/{n})")
            p = os.path.join(td, f"part_{i:04d}.mp3")
            synthesize(ch, p, options)
            parts.append(p)

        progress(86, "ভয়েসের অংশগুলো জোড়া লাগানো হচ্ছে")
        voice = os.path.join(td, "voice.mp3")
        _concat(parts, voice)

        if music_path:
            progress(92, "মিউজিকের সাথে মেশানো হচ্ছে")
            mix(voice, music_path, out_path, music_db)
        else:
            progress(95, "ফাইল তৈরি হচ্ছে")
            _run(["ffmpeg", "-y", "-loglevel", "error", "-i", voice, "-ar", "44100", "-ac", "2",
                  "-c:a", "libmp3lame", "-q:a", "2", out_path])

    progress(100, "শেষ")
    return out_path
