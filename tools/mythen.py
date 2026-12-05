"""Mythen: bouwt de verzameling mythologische verhalen.

    python tools/mythen.py beelden   # maakt ontbrekende plaatjes met Gemini (kost geld)
    python tools/mythen.py bouw      # maakt verhalen/*.html en data/verhalen.json
    python tools/mythen.py alles     # allebei
    python tools/mythen.py tel <slug>    # telt de tekens (credits) voor het luisterboek, zonder iets in te spreken
    python tools/mythen.py audio <slug>  # spreekt het verhaal in met ElevenLabs (kost credits) en bouwt opnieuw

Een verhaal staat in bron/<datum>-<slug>.md: kopregels (sleutel: waarde), dan een regel '---', dan de tekst in eenvoudige
Markdown. Een regel [[figuur:zeus]] zet daar het portret van die figuur neer (uit data/figuren.json). Elk portret wordt
maar één keer gemaakt en daarna in elk verhaal hergebruikt, zodat Zeus er overal hetzelfde uitziet.

De Gemini-sleutel komt uit de omgevingsvariabele GEMINI_API_KEY, of uit geheim.env (GEMINI_API_KEY=...), of uit
../dnd-dungeonmaster/instellingen.env; de ElevenLabs-sleutel (ELEVENLABS_API_KEY) op dezelfde plekken. Alleen de standaardbibliotheek en Pillow zijn nodig.
"""
import base64
import html
import io
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRON = ROOT / "bron"
DATA = ROOT / "data"
VERHALEN = ROOT / "verhalen"
FIGUURBEELDEN = ROOT / "beelden" / "figuren"
SCENEBEELDEN = ROOT / "beelden" / "scenes"
STIJL_MAP = ROOT / "stijl"
FIGUREN = DATA / "figuren.json"
INDEX = DATA / "verhalen.json"
PANTHEONS = DATA / "pantheons.json"

API = os.environ.get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com")
MODEL = os.environ.get("MYTHEN_BEELDMODEL", "gemini-nano-banana-2.1")
DENKEN = {"gemini-nano-banana-2.1": "minimal"}
SITE = os.environ.get("MYTHEN_SITE", "https://simonbaijens.github.io/mythen/")

# Dezelfde schilderstijl als de plaatjes van de AI Dungeon Master, toegespitst op mythen.
STIJL = ("Painted fantasy illustration in the style of the Dungeons & Dragons Starter Set (Heroes of the Borderlands): a "
         "digital painting with soft, visible brushwork, crisp detail on faces and focal points and looser strokes toward "
         "the edges, warm natural earth tones (browns, ochres, olive greens) with small teal accents, golden light with cool "
         "lavender-blue shadows and soft atmospheric haze, expressive faces, realistic proportions, clothing, jewelry, "
         "armor and objects full of detail that fit the ancient culture of the myth. Heroic, mythic and family-friendly, "
         "not grimdark, no gore. Not photorealistic, not anime, not a 3D render. No text, no letters, no frame, no watermark.")

# Gekozen ontwerp (proef B, 25 nov 2026): goden en titanen zijn deels gemaakt van hun eigen element.
RICHTING = ("Elemental character design: the body itself is partly made of the god's domain, as if nature and the god are "
            "one: materials like stone, earth, water, seaweed, coral, roots, moss, storm clouds, lightning, flame, smoke or "
            "starlight grow out of and replace parts of skin, hair and beard, with mythic ornaments and softly glowing eyes. "
            "Gods and titans are clearly supernatural beings, not normal humans; titans are colossal. Mortal humans look "
            "normal. No letters, runes or symbols that look like writing.")

# Stijlvoorbeelden: lokaal de plaatjes uit het D&D-boek (staan niet in de publieke repo). Zijn die er niet (zoals in de
# cloud), dan gaan de eerste portretten uit deze verzameling zelf mee als stijlanker.
STIJL_PORTRET = ("mallyn.webp", "kalista.webp")
STIJL_SCENE = ("wildernis.webp", "kalista.webp")
STIJLANKERS = ("zeus.jpg", "rhea.jpg")
MIME = {".webp": "image/webp", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}


# ---------------------------------------------------------------- bronnen lezen

def lees_verhaal(pad: Path) -> dict:
    tekst = pad.read_text(encoding="utf-8")
    kop, _, lijf = tekst.partition("\n---\n")
    meta = {}
    for regel in kop.splitlines():
        if ":" in regel:
            sleutel, _, waarde = regel.partition(":")
            meta[sleutel.strip()] = waarde.strip()
    meta["figuren"] = [f.strip() for f in meta.get("figuren", "").split(",") if f.strip()]
    meta["slug"] = re.sub(r"^\d{4}-\d{2}-\d{2}-", "", pad.stem)
    meta["lijf"] = lijf.strip()
    for verplicht in ("titel", "mythologie", "datum"):
        if not meta.get(verplicht):
            raise SystemExit(f"{pad.name}: '{verplicht}' ontbreekt in de kop")
    return meta


def alle_verhalen() -> list:
    # Nieuwste eerst; twee verhalen op dezelfde dag staan op volgorde van het moment dat het bronbestand ontstond.
    paden = sorted(BRON.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    return sorted((lees_verhaal(p) for p in paden), key=lambda v: v["datum"], reverse=True)


def figuren() -> dict:
    return json.loads(FIGUREN.read_text(encoding="utf-8"))


def figuren_in(verhaal: dict) -> list:
    """Alle figuren uit de kop én uit [[figuur:...]]-regels, in volgorde, zonder dubbele."""
    ids = verhaal["figuren"] + re.findall(r"\[\[figuur:([a-z0-9_-]+)\]\]", verhaal["lijf"])
    return list(dict.fromkeys(ids))


# ---------------------------------------------------------------- Gemini

def sleutel(naam: str = "GEMINI_API_KEY") -> str:
    if os.environ.get(naam):
        return os.environ[naam]
    for pad in (ROOT / "geheim.env", ROOT.parent / "dnd-dungeonmaster" / "instellingen.env"):
        if pad.is_file():
            for regel in pad.read_text(encoding="utf-8").splitlines():
                if regel.startswith(naam + "="):
                    return regel.split("=", 1)[1].strip().strip('"')
    raise SystemExit(f"Geen sleutel {naam} gevonden (omgevingsvariabele, geheim.env of de D&D-instellingen).")


def stijlvoorbeelden(soort: str) -> list:
    namen = STIJL_PORTRET if soort == "portret" else STIJL_SCENE
    paden = [STIJL_MAP / n for n in namen if (STIJL_MAP / n).is_file()]
    if not paden:
        paden = [FIGUURBEELDEN / n for n in STIJLANKERS if (FIGUURBEELDEN / n).is_file()]
    return paden


def plaatje_uit(antwoord: dict):
    blokken = [blok for stap in antwoord.get("steps") or [] if isinstance(stap, dict) and stap.get("type") == "model_output"
               for blok in stap.get("content") or []]
    if isinstance(antwoord.get("output_image"), dict):
        blokken.append(antwoord["output_image"])
    for kandidaat in antwoord.get("candidates") or []:
        for deel in ((kandidaat or {}).get("content") or {}).get("parts") or []:
            inline = deel.get("inlineData") or deel.get("inline_data")
            if inline:
                blokken.append({"type": "image", "data": inline.get("data")})
    for blok in reversed(blokken):
        if isinstance(blok, dict) and blok.get("type") == "image" and blok.get("data"):
            return base64.b64decode(blok["data"])
    return None


def teken(prompt: str, voorbeelden: list, verhouding: str) -> bytes:
    invoer = [{"type": "text", "text": prompt}]
    for pad in voorbeelden:
        invoer.append({"type": "image", "mime_type": MIME.get(pad.suffix.lower(), "image/png"),
                       "data": base64.b64encode(pad.read_bytes()).decode()})
    body = {"model": MODEL, "input": invoer, "store": False,
            "response_format": {"type": "image", "mime_type": "image/jpeg", "aspect_ratio": verhouding, "image_size": "1K"}}
    if MODEL in DENKEN:
        body["generation_config"] = {"thinking_level": DENKEN[MODEL]}
    vraag = urllib.request.Request(f"{API}/v1beta/interactions", data=json.dumps(body).encode(), method="POST",
                                   headers={"x-goog-api-key": sleutel(), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(vraag, timeout=240) as r:
            antwoord = json.loads(r.read())
    except urllib.error.HTTPError as fout:
        raise RuntimeError(f"Gemini gaf {fout.code}: {fout.read()[:400].decode(errors='replace')}") from fout
    data = plaatje_uit(antwoord if isinstance(antwoord, dict) else {})
    if not data:
        raise RuntimeError("Gemini gaf geen plaatje terug (filter?): " + json.dumps(antwoord)[:400])
    return data


def bewaar(data: bytes, pad: Path, breedte: int):
    """Verkleind en als lichte JPEG: prettig voor Instapaper, de Kobo en de telefoon."""
    from PIL import Image
    beeld = Image.open(io.BytesIO(data)).convert("RGB")
    if beeld.width > breedte:
        beeld = beeld.resize((breedte, round(beeld.height * breedte / beeld.width)), Image.LANCZOS)
    pad.parent.mkdir(parents=True, exist_ok=True)
    beeld.save(pad, "JPEG", quality=82, optimize=True, progressive=True)


def portret_prompt(figuur: dict, aantal: int) -> str:
    delen = [f"A character portrait of {figuur['prompt']}",
             f"Character design: {RICHTING}",
             "Composition: a head-and-shoulders vignette, the face in the upper middle and turned slightly toward the "
             "viewer, the painted figure fading softly into a plain light parchment background, like the character art in "
             "the style reference images."]
    if aantal:
        delen.append(f"The {aantal} attached images are style references: use them only for the painting style, the "
                     "colors and the light, and never copy what is in them.")
    delen.append(f"Style: {STIJL}")
    return "\n".join(delen)


def scene_figuren(verhaal: dict) -> list:
    """Figuren die in het openingsbeeld staan (kopregel 'scenefiguren:'), met een bestaand portret."""
    ids = [f.strip() for f in verhaal.get("scenefiguren", "").split(",") if f.strip()]
    return [f for f in ids if (FIGUURBEELDEN / f"{f}.jpg").is_file()]


def scene_prompt(verhaal: dict, personages: list, aantal_stijl: int) -> str:
    """personages: [(naam, beschrijving)] in dezelfde volgorde als de portretten die als eerste meegaan."""
    delen = [f"A scene from {verhaal['mythologie']} mythology: {verhaal['scene']}",
             "Composition: a wide, cinematic scene with a clear focal point, showing both the place and the characters, "
             "with depth and soft atmospheric haze.",
             f"Character design: {RICHTING}"]
    if personages:
        regels = "; ".join(f"image {i + 1} is {naam}" for i, (naam, _) in enumerate(personages))
        delen.append(f"The first {len(personages)} attached images are character portraits from the same story ({regels}). "
                     "These characters must look exactly like their portraits in this scene: the same face, hair, beard, "
                     "skin, elemental features, colors, clothing, crown and objects. Where the scene text describes a "
                     "character differently, follow the portrait. Only pose, expression and lighting may change.")
    if aantal_stijl:
        delen.append(f"The last {aantal_stijl} attached images are style references: use them only for the painting "
                     "style, the colors and the light, and never copy what is in them.")
    delen.append(f"Style: {STIJL}")
    return "\n".join(delen)


def maak_beelden(alleen: str = "") -> None:
    alle = figuren()
    for verhaal in alle_verhalen():
        if alleen and verhaal["slug"] != alleen:
            continue
        for fid in figuren_in(verhaal):
            if fid not in alle:
                raise SystemExit(f"{verhaal['slug']}: figuur '{fid}' staat niet in data/figuren.json")
            pad = FIGUURBEELDEN / f"{fid}.jpg"
            if pad.is_file():
                continue
            print(f"  portret {fid} ...", flush=True)
            vb = stijlvoorbeelden("portret")
            bewaar(teken(portret_prompt(alle[fid], len(vb)), vb, "1:1"), pad, 900)
        pad = SCENEBEELDEN / f"{verhaal['slug']}.jpg"
        if verhaal.get("scene") and not pad.is_file():
            print(f"  openingsbeeld {verhaal['slug']} ...", flush=True)
            # Eerst de portretten (hierboven gemaakt), zodat iedereen in het openingsbeeld er hetzelfde uitziet.
            ids = scene_figuren(verhaal)
            portretten = [FIGUURBEELDEN / f"{f}.jpg" for f in ids]
            vb = stijlvoorbeelden("scene")[:1] if portretten else stijlvoorbeelden("scene")
            personages = [(alle[f]["naam"], alle[f]["prompt"]) for f in ids]
            bewaar(teken(scene_prompt(verhaal, personages, len(vb)), portretten + vb, "16:9"), pad, 1400)


# ---------------------------------------------------------------- pagina's bouwen

def inline(tekst: str) -> str:
    t = html.escape(tekst, quote=False)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", lambda m: f'<a href="{html.escape(m[2])}">{m[1]}</a>', t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"\*(.+?)\*", r"<em>\1</em>", t)
    return t


def figuur_html(fid: str, alle: dict, pad_terug: str) -> str:
    f = alle[fid]
    if not (FIGUURBEELDEN / f"{fid}.jpg").is_file():
        return ""
    return (f'<figure class="figuur" id="figuur-{fid}"><img src="{pad_terug}beelden/figuren/{fid}.jpg" '
            f'alt="{html.escape(f["naam"])}" width="900" height="900" loading="lazy">'
            f'<figcaption><strong>{html.escape(f["naam"])}</strong> · {html.escape(f["titel"])}</figcaption></figure>')


SPREKER = re.compile(r"\{([a-z0-9_-]+)\}\s*")  # {odin} vóór een citaat: wie het zegt (alleen voor het luisterboek)


def blokken(lijf: str) -> list:
    """De tekst als lijst van blokken: ("p", tekst), ("h2", tekst), ("ul", [regels]) of ("figuur", id).
    De volgorde is ook de nummering die het luisterboek gebruikt om tijden aan alinea's te koppelen."""
    uit, alinea, lijst = [], [], []

    def sluit():
        if alinea:
            uit.append(("p", " ".join(alinea)))
            alinea.clear()
        if lijst:
            uit.append(("ul", list(lijst)))
            lijst.clear()

    for regel in lijf.splitlines():
        r = regel.strip()
        m = re.fullmatch(r"\[\[figuur:([a-z0-9_-]+)\]\]", r)
        if not r:
            sluit()
        elif m:
            sluit()
            uit.append(("figuur", m[1]))
        elif r.startswith("## "):
            sluit()
            uit.append(("h2", r[3:]))
        elif r.startswith("- "):
            if alinea:
                sluit()
            lijst.append(r[2:])
        else:
            if lijst:
                sluit()
            alinea.append(r)
    sluit()
    return uit


def citaten_html(tekst: str) -> str:
    """Wat een figuur zegt (citaten met een {spreker} ervoor) krijgt een eigen kleur, net als de koppen."""
    m = SPREKER.match(tekst)
    standaard = m[1] if m else None
    if not standaard and not SPREKER.search(tekst):
        return inline(tekst)
    if standaard and not CITAAT.search(tekst):
        return f'<span class="citaat" data-spreker="{standaard}">{inline(SPREKER.sub("", tekst))}</span>'
    uit, pos, spreker = [], 0, standaard
    for c in CITAAT.finditer(tekst):
        voor = tekst[pos:c.start()]
        tags = SPREKER.findall(voor)
        spreker = tags[-1] if tags else spreker
        if spreker:
            uit.append(inline(SPREKER.sub("", voor)))
            uit.append(f'<span class="citaat" data-spreker="{spreker}">{inline(c[0])}</span>')
            pos = c.end()
    uit.append(inline(SPREKER.sub("", tekst[pos:])))
    return "".join(uit)


def markdown(lijf: str, alle: dict, pad_terug: str, tijden: dict = None) -> str:
    tijden = tijden or {}
    uit = []
    for i, (soort, inhoud) in enumerate(blokken(lijf)):
        t = f' data-t="{tijden[str(i)]}"' if str(i) in tijden else ""
        if soort == "figuur":
            uit.append(figuur_html(inhoud, alle, pad_terug))
        elif soort == "ul":
            uit.append("<ul>" + "".join(f"<li>{inline(SPREKER.sub('', x))}</li>" for x in inhoud) + "</ul>")
        else:
            tekst = citaten_html(inhoud) if soort == "p" else inline(SPREKER.sub('', inhoud))
            uit.append(f"<{soort}{t}>{tekst}</{soort}>")
    return "\n".join(x for x in uit if x)


MAANDEN = "januari februari maart april mei juni juli augustus september oktober november december".split()


def mooie_datum(iso: str) -> str:
    j, m, d = iso.split("-")
    return f"{int(d)} {MAANDEN[int(m) - 1]} {j}"


def leestijd(lijf: str) -> int:
    return max(1, round(len(SPREKER.sub("", re.sub(r"\[\[.*?\]\]", "", lijf)).split()) / 240))


PAGINA = """<!doctype html>
<html lang="nl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{titel} · Mythen</title>
<meta name="description" content="{samenvatting}">
<meta name="author" content="Mythen">
<meta property="og:type" content="article">
<meta property="og:title" content="{titel}">
<meta property="og:description" content="{samenvatting}">
{og_beeld}
<meta name="theme-color" content="#171310">
<link rel="stylesheet" href="../verhaal.css?v=5">
</head>
<body>
<nav class="terug"><a href="../">← Alle mythen</a>{luisterknop}</nav>
<article>
<header>
<p class="mythologie">{mythologie} · <time datetime="{datum}">{mooie_datum}</time> · {leestijd} min lezen</p>
<h1>{titel}</h1>
<p class="ondertitel">{ondertitel}</p>
</header>
{scene}
{lijf}
</article>
<footer class="voet"><a href="../">Mythen</a> · een verhaal per dag</footer>
{speler}
</body>
</html>
"""


def bouw() -> None:
    alle = figuren()
    index = []
    VERHALEN.mkdir(exist_ok=True)
    for v in alle_verhalen():
        scene_pad = SCENEBEELDEN / f"{v['slug']}.jpg"
        scene = (f'<figure class="scene"><img src="../beelden/scenes/{v["slug"]}.jpg" alt="{html.escape(v["titel"])}" '
                 f'width="1400" height="788"></figure>') if scene_pad.is_file() else ""
        og = (f'<meta property="og:image" content="{SITE}beelden/scenes/{v["slug"]}.jpg">'
              if scene_pad.is_file() else "")
        geluid = lees_tijden(v["slug"])
        lijf = markdown(v["lijf"], alle, "../", geluid["tijden"] if geluid else None)
        luisterknop = speler = ""
        if geluid:
            minuten = max(1, round(geluid["duur"] / 60))
            luisterknop = (f'<button class="luister" id="luister" type="button">'
                           f'<span class="luister-icoon" aria-hidden="true">▶</span> Luister · {minuten} min</button>')
            speler = SPELER.format(slug=v["slug"], titel=html.escape(v["titel"]), mythologie=html.escape(v["mythologie"]),
                                   beeld=f"../beelden/scenes/{v['slug']}.jpg" if scene_pad.is_file() else "",
                                   duur=geluid["duur"], v=geluid.get("versie", 1))
        if scene:  # na het verhaal nog een keer het openingsbeeld, om rustig te bekijken
            slot = scene.replace('class="scene"', 'class="scene slot"', 1)
            lijf = (lijf.replace("<h2>Achtergrond</h2>", slot + "\n<h2>Achtergrond</h2>", 1)
                    if "<h2>Achtergrond</h2>" in lijf else lijf + "\n" + slot)
        lees = leestijd(v["lijf"])
        pagina = PAGINA.format(titel=html.escape(v["titel"]), ondertitel=html.escape(v.get("ondertitel", "")),
                               samenvatting=html.escape(v.get("samenvatting", "")), mythologie=html.escape(v["mythologie"]),
                               datum=v["datum"], mooie_datum=mooie_datum(v["datum"]), leestijd=lees, scene=scene,
                               og_beeld=og, lijf=lijf, luisterknop=luisterknop, speler=speler)
        (VERHALEN / f"{v['slug']}.html").write_text(pagina, encoding="utf-8")
        index.append({"slug": v["slug"], "titel": v["titel"], "ondertitel": v.get("ondertitel", ""),
                      "mythologie": v["mythologie"], "datum": v["datum"], "samenvatting": v.get("samenvatting", ""),
                      "leestijd": lees, "luistertijd": max(1, round(geluid["duur"] / 60)) if geluid else 0, "beeld": f"beelden/scenes/{v['slug']}.jpg" if scene_pad.is_file() else "",
                      "figuren": [f for f in figuren_in(v) if (FIGUURBEELDEN / f"{f}.jpg").is_file()]})
    INDEX.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  {len(index)} verhaal/verhalen gebouwd")


def controleer_pantheons() -> None:
    """Kijkt of elke naam in data/pantheons.json bestaat, en meldt figuren die nu een portret hebben.

    Een figuur die in een verhaal komt, krijgt in figuren.json hetzelfde id als in het pantheon. Dan verschijnt
    het portret vanzelf in de stamboom; de korte tekst in pantheons.json mag dan weg (figuren.json gaat voor)."""
    if not PANTHEONS.is_file():
        return
    alle = figuren()
    for myth, p in json.loads(PANTHEONS.read_text(encoding="utf-8")).items():
        bekend = set(p.get("personen", {})) | set(alle)
        namen = []
        for w in p.get("weergaven", []):
            namen += list(w.get("plaats", {}))
            for g in w.get("gezinnen", []):
                namen += g["ouders"] + g["kinderen"]
            for h in w.get("huwelijken", []):
                namen += h[:2]
            for z in w.get("zones", []):
                namen += z["bewoners"]
            if w.get("soort") == "hof":
                namen += [w["midden"]["id"]] + [k["id"] for k in w["kring"]]
        for n in sorted(set(namen) - bekend):
            print(f"  ! pantheon {myth}: '{n}' staat niet in personen of figuren.json")
        for n in sorted(set(p.get("personen", {})) & set(alle)):
            print(f"  · pantheon {myth}: '{n}' heeft nu een portret; de tekst in pantheons.json kan weg")


# ---------------------------------------------------------------- luisterboek (ElevenLabs)
#
# Een verhaal wordt één keer ingesproken en als audio/<slug>.mp3 op de site gezet; luisteren kost daarna niets meer.
# De verteller leest alles, behalve citaten die in de bron een spreker hebben: {odin} 'Wie ben jij?' zei hij.
# Een {id} vooraan in een alinea geldt voor alle citaten in die alinea; staat er geen citaat in, dan spreekt die
# figuur de hele alinea. Elk stukje komt in audio-cache/ (niet in git), zodat opnieuw bouwen geen credits kost.

AUDIO = ROOT / "audio"
AUDIOCACHE = ROOT / "audio-cache"
STEMMEN = DATA / "stemmen.json"
EL_API = os.environ.get("ELEVENLABS_BASE_URL", "https://api.elevenlabs.io")
FORMAAT = "mp3_44100_64"
CITAAT = re.compile(r"(?<![\w'])'(?!s\s|t\s|n\s)(.+?)'(?![\w])")
STILTE = {"zin": 0.15, "alinea": 0.55, "kop_voor": 0.8, "kop_na": 0.7}

SPELER = """<div class="speler" id="speler" hidden data-slug="{slug}" data-titel="{titel}" data-mythologie="{mythologie}" data-beeld="{beeld}" data-duur="{duur}">
<button class="sp-knop sp-sprong" id="sp-terug" type="button" aria-label="15 seconden terug">−15</button>
<button class="sp-knop sp-speel" id="sp-speel" type="button" aria-label="Afspelen">▶</button>
<button class="sp-knop sp-sprong" id="sp-vooruit" type="button" aria-label="30 seconden vooruit">+30</button>
<div class="sp-balk"><input type="range" id="sp-plek" min="0" max="{duur}" step="1" value="0" aria-label="Plek in het verhaal"><span class="sp-tijd" id="sp-tijd">0:00</span></div>
<audio id="sp-audio" src="../audio/{slug}.mp3?v={v}" preload="metadata"></audio>
</div>
<script src="../luister.js?v=1"></script>"""


def lees_tijden(slug: str):
    pad = AUDIO / f"{slug}.json"
    return json.loads(pad.read_text(encoding="utf-8")) if pad.is_file() and (AUDIO / f"{slug}.mp3").is_file() else None


def spraaktekst(tekst: str) -> str:
    """Wat er hardop gelezen wordt: zonder opmaak, links en sprekers."""
    t = SPREKER.sub("", tekst)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    t = t.replace("**", "").replace("*", "")
    return re.sub(r"\s+", " ", t).strip()


def onderdelen(tekst: str) -> list:
    """Splitst een alinea in [(stem, tekst)]: verteller voor de vertelling, figuren voor hun eigen citaten."""
    m = SPREKER.match(tekst)
    standaard = m[1] if m else None
    if standaard and not CITAAT.search(tekst):
        return [(standaard, spraaktekst(tekst))]
    stukken, pos, spreker = [], 0, standaard
    for c in CITAAT.finditer(tekst):
        voor = tekst[pos:c.start()]
        tags = SPREKER.findall(voor)
        if tags:
            spreker = tags[-1]
        if spreker:
            stukken.append(("verteller", voor))
            stukken.append((spreker, c[1].strip()))
            pos = c.end()
    stukken.append(("verteller", tekst[pos:]))
    # 'Ik heet Vegtam,' zei Odin. → het citaat is af, dus een punt; 'Wie van de Asen,' zei ze, 'wil...' → loopt door
    for n in range(len(stukken) - 1):
        stem, s = stukken[n]
        if stem != "verteller" and s.endswith(",") and not stukken[n + 1][1].strip().endswith(","):
            stukken[n] = (stem, s[:-1] + ".")
    uit = []
    for stem, s in stukken:
        s = spraaktekst(s).lstrip(",;: ").strip()
        if not re.search(r"\w", s):
            continue
        if uit and uit[-1][0] == stem:
            uit[-1] = (stem, uit[-1][1] + " " + s)
        else:
            uit.append((stem, s))
    return uit


def luisterscript(v: dict) -> list:
    """[(blokindex of None, soort, [(stem, tekst)])] van titel tot vóór de Achtergrond."""
    script = [(None, "kop", [("verteller", f"{v['titel']}. {v.get('ondertitel', '')}".strip())])]
    for i, (soort, inhoud) in enumerate(blokken(v["lijf"])):
        if soort == "h2" and inhoud.strip().lower() in ("achtergrond", "bronnen"):
            break
        if soort == "h2":
            script.append((i, "kop", [("verteller", spraaktekst(inhoud))]))
        elif soort == "p":
            script.append((i, "alinea", onderdelen(inhoud)))
        elif soort == "ul":
            script.append((i, "alinea", [("verteller", spraaktekst(" ".join(inhoud)))]))
    return script


def mp3_frames(data: bytes):
    """Losse MPEG-audioframes (zonder ID3- en Xing/Info-kop), met samplerate en samples per frame."""
    i = 0
    if data[:3] == b"ID3":
        i = 10 + ((data[6] & 127) << 21 | (data[7] & 127) << 14 | (data[8] & 127) << 7 | (data[9] & 127))
    frames, sr, per = [], 44100, 1152
    while i + 4 <= len(data):
        b1, b2, b3 = data[i + 1], data[i + 2], data[i + 3]
        if data[i] != 0xFF or (b1 & 0xE0) != 0xE0:
            i += 1
            continue
        versie, laag, br_i, sr_i, pad = (b1 >> 3) & 3, (b1 >> 1) & 3, b2 >> 4, (b2 >> 2) & 3, (b2 >> 1) & 1
        if laag != 1 or br_i in (0, 15) or sr_i == 3 or versie == 1:
            i += 1
            continue
        if versie == 3:  # MPEG-1
            br = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)[br_i]
            sr, per = (44100, 48000, 32000)[sr_i], 1152
            lengte = 144 * br * 1000 // sr + pad
        else:  # MPEG-2 / 2.5
            br = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)[br_i]
            sr, per = (22050, 24000, 16000)[sr_i] // (1 if versie == 2 else 2), 576
            lengte = 72 * br * 1000 // sr + pad
        frame = data[i:i + lengte]
        if b"Xing" not in frame[:64] and b"Info" not in frame[:64]:
            frames.append(frame)
        i += lengte
    return frames, sr, per


def stilte(voorbeeld: bytes, seconden: float, sr: int, per: int) -> list:
    """Stille frames: dezelfde kop als een echt frame (zonder padding), de rest nullen."""
    kop = bytes([voorbeeld[0], voorbeeld[1], voorbeeld[2] & 0xFD, voorbeeld[3]])
    lengte = len(voorbeeld) - ((voorbeeld[2] >> 1) & 1)
    return [kop + bytes(lengte - 4)] * max(0, round(seconden * sr / per))


def stemmen() -> dict:
    return json.loads(STEMMEN.read_text(encoding="utf-8"))


def stukje_pad(stem: dict, model: str, tekst: str) -> Path:
    import hashlib
    sleutel_ = json.dumps([model, FORMAAT, stem["voice_id"], stem.get("toon", ""), tekst], ensure_ascii=False)
    return AUDIOCACHE / f"{hashlib.sha1(sleutel_.encode('utf-8')).hexdigest()}.mp3"


def spreek(stem: dict, model: str, tekst: str, api_sleutel: str) -> bytes:
    pad = stukje_pad(stem, model, tekst)
    if pad.is_file():
        return pad.read_bytes()
    toon = stem.get("toon", "").strip()
    body = {"text": f"{toon} {tekst}".strip() if toon and model in ("eleven_v3", "eleven_v4") else tekst,
            "model_id": model, "language_code": "nl"}
    if stem.get("instellingen"):
        body["voice_settings"] = stem["instellingen"]
    url = f"{EL_API}/v1/text-to-speech/{stem['voice_id']}?output_format={FORMAAT}"
    for poging in range(5):
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"xi-api-key": api_sleutel, "Content-Type": "application/json",
                                              "Accept": "audio/mpeg"})
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                data = r.read()
            break
        except urllib.error.HTTPError as e:
            fout = e.read()[:400].decode("utf-8", "replace")
            if e.code in (429, 500, 502, 503, 504) and poging < 4:
                import time
                time.sleep(4 * (poging + 1))
                continue
            raise SystemExit(f"ElevenLabs gaf fout {e.code} voor stem {stem.get('naam')}: {fout}")
    AUDIOCACHE.mkdir(exist_ok=True)
    pad.write_bytes(data)
    return data


def maak_audio(slug: str, alleen_tellen: bool = False) -> None:
    verhaal = next((v for v in alle_verhalen() if v["slug"] == slug), None)
    if not verhaal:
        raise SystemExit(f"Geen verhaal met slug '{slug}'")
    cast = stemmen()
    model = cast.get("model", "eleven_v4")
    script = luisterscript(verhaal)
    nodig = {s for _, _, delen in script for s, _ in delen}
    ontbreekt = sorted(nodig - set(cast["stemmen"]))
    if ontbreekt:
        raise SystemExit(f"Geen stem in data/stemmen.json voor: {', '.join(ontbreekt)}")
    per_stem, totaal, nieuw = {}, 0, 0
    for _, _, delen in script:
        for s, t in delen:
            per_stem[s] = per_stem.get(s, 0) + len(t)
            totaal += len(t)
            if not stukje_pad(cast["stemmen"][s], model, t).is_file():
                nieuw += len(t)
    print(f"  {verhaal['titel']}: {totaal} tekens, waarvan {nieuw} nog niet ingesproken (ongeveer {nieuw} credits met {model})")
    for s, n in sorted(per_stem.items(), key=lambda x: -x[1]):
        print(f"    {s:<12} {cast['stemmen'][s].get('naam', ''):<10} {n:>6} tekens")
    if alleen_tellen:
        return
    api_sleutel = sleutel("ELEVENLABS_API_KEY")
    alle_frames, tijden, tijd, sr, per, voorbeeld = [], {}, 0.0, 44100, 1152, None

    def voeg_toe(frames):
        nonlocal tijd
        alle_frames.extend(frames)
        tijd += len(frames) * per / sr

    for n, (blok, soort, delen) in enumerate(script):
        if soort == "kop" and n and voorbeeld:
            voeg_toe(stilte(voorbeeld, STILTE["kop_voor"], sr, per))
        if blok is not None:
            tijden[str(blok)] = round(tijd, 2)
        for k, (s, t) in enumerate(delen):
            print(f"    [{n + 1}/{len(script)}] {s}: {t[:60]}")
            frames, sr, per = mp3_frames(spreek(cast["stemmen"][s], model, t, api_sleutel))
            if not frames:
                continue
            voorbeeld = voorbeeld or frames[0]
            if k:
                voeg_toe(stilte(voorbeeld, STILTE["zin"], sr, per))
            voeg_toe(frames)
        if voorbeeld:
            voeg_toe(stilte(voorbeeld, STILTE["kop_na"] if soort == "kop" else STILTE["alinea"], sr, per))
    AUDIO.mkdir(exist_ok=True)
    (AUDIO / f"{slug}.mp3").write_bytes(b"".join(alle_frames))
    oud = lees_tijden(slug) or {}
    (AUDIO / f"{slug}.json").write_text(json.dumps({"duur": round(tijd, 1), "versie": oud.get("versie", 0) + 1,
                                                    "model": model, "tijden": tijden}, indent=1), encoding="utf-8")
    print(f"  audio/{slug}.mp3: {tijd / 60:.1f} minuten, {len(b''.join(alle_frames)) / 1e6:.1f} MB")


if __name__ == "__main__":
    actie = sys.argv[1] if len(sys.argv) > 1 else "alles"
    if actie in ("audio", "tel"):
        if len(sys.argv) < 3:
            raise SystemExit("Gebruik: python tools/mythen.py audio <slug>   (of 'tel <slug>' om alleen te tellen)")
        maak_audio(sys.argv[2], alleen_tellen=actie == "tel")
        if actie == "audio":
            bouw()
        raise SystemExit(0)
    if actie in ("beelden", "alles"):
        maak_beelden(sys.argv[2] if len(sys.argv) > 2 else "")
    if actie in ("bouw", "alles"):
        bouw()
        controleer_pantheons()
