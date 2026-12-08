// Vercel API: সঠিক key দিলে ক্লোন ভয়েসের স্যাম্পল দেয়।
// ভয়েস ফাইল voices/ ফোল্ডারে (mp3 + manifest.json)। প্রবেশের key একই ENGINE_KEY।
const crypto = require("crypto");
const fs = require("fs");
const path = require("path");

function sameKey(a, b) {
  const ha = crypto.createHash("sha256").update(String(a)).digest();
  const hb = crypto.createHash("sha256").update(String(b)).digest();
  return crypto.timingSafeEqual(ha, hb);
}

function voicesDir() {
  const c = [
    path.join(process.cwd(), "voices"),
    path.join(__dirname, "..", "voices"),
    path.join(process.cwd(), "dubbing-site", "voices"),
    "/var/task/voices",
    "/var/task/dubbing-site/voices",
  ];
  for (const d of c) {
    try { if (fs.statSync(path.join(d, "manifest.json")).isFile()) return d; } catch (e) { /* পরেরটা */ }
  }
  return null;
}

module.exports = (req, res) => {
  res.setHeader("Cache-Control", "no-store");
  if (req.method !== "GET") return res.status(405).json({ error: "GET ছাড়া চলবে না" });

  const expected = process.env.ENGINE_KEY;
  if (!expected) return res.status(500).json({ error: "key সেট করা নেই" });
  const given = req.headers["x-engine-key"];
  if (!given || !sameKey(given, expected)) return res.status(401).json({ error: "key মেলেনি" });

  try {
    const dir = voicesDir();
    if (!dir) return res.status(200).json({ voices: [] });
    const manifest = JSON.parse(fs.readFileSync(path.join(dir, "manifest.json"), "utf8"));
    const voices = manifest.map((v) => ({
      id: v.id, label: v.label, gender: v.gender,
      b64: fs.readFileSync(path.join(dir, v.id + ".mp3")).toString("base64"),
    }));
    return res.status(200).json({ voices });
  } catch (e) {
    return res.status(500).json({ error: "ভয়েস পড়তে সমস্যা" });
  }
};
