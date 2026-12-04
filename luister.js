// Luisterboek op een verhaalpagina: afspelen en pauzeren, verder waar je was, doorspelen met het scherm op slot
// (gewone <audio> plus Media Session), en tikken op een alinea om daar verder te luisteren.
(() => {
  const speler = document.getElementById("speler");
  const audio = document.getElementById("sp-audio");
  const knop = document.getElementById("luister");
  if (!speler || !audio) return;
  const $ = (id) => document.getElementById(id);
  const speel = $("sp-speel"), plek = $("sp-plek"), tijdTekst = $("sp-tijd");
  const slug = speler.dataset.slug;
  const SLEUTEL = "mythen-luister-" + slug;
  const duur = () => (isFinite(audio.duration) && audio.duration) || +speler.dataset.duur;
  const blokken = [...document.querySelectorAll("article [data-t]")].map((el) => ({ el, t: +el.dataset.t }));
  let actief = false, huidig = null, schuift = false;

  const mmss = (s) => { s = Math.max(0, Math.floor(s)); const m = Math.floor(s / 60); return m + ":" + String(s % 60).padStart(2, "0"); };
  const bewaar = () => { if (audio.currentTime > 1) localStorage.setItem(SLEUTEL, String(Math.floor(audio.currentTime))); };
  const bewaard = () => { const t = +localStorage.getItem(SLEUTEL) || 0; return t < duur() - 10 ? t : 0; };

  function toonKnop() {
    if (!knop) return;
    const t = bewaard();
    const label = audio.paused ? (t > 5 ? "Verder luisteren · " + mmss(t) : knop.dataset.label) : "Pauze";
    knop.innerHTML = `<span class="luister-icoon" aria-hidden="true">${audio.paused ? "▶" : "❚❚"}</span> ${label}`;
  }
  if (knop) { knop.dataset.label = knop.textContent.replace("▶", "").trim(); toonKnop(); }

  function activeer() {
    if (actief) return;
    actief = true;
    speler.hidden = false;
    document.body.classList.add("luistert");
  }

  async function start(vanaf) {
    activeer();
    if (vanaf != null) audio.currentTime = vanaf;
    else if (audio.currentTime < 1) { const t = bewaard(); if (t) audio.currentTime = Math.max(0, t - 2); }
    try { await audio.play(); } catch (e) { /* bv. geen netwerk; de knop blijft dan op afspelen staan */ }
  }
  const wissel = () => (audio.paused ? start() : audio.pause());

  knop && knop.addEventListener("click", wissel);
  speel.addEventListener("click", wissel);
  $("sp-terug").addEventListener("click", () => { audio.currentTime = Math.max(0, audio.currentTime - 15); });
  $("sp-vooruit").addEventListener("click", () => { audio.currentTime = Math.min(duur(), audio.currentTime + 30); });
  plek.addEventListener("input", () => { schuift = true; tijdTekst.textContent = mmss(plek.value) + " / " + mmss(duur()); });
  plek.addEventListener("change", () => { schuift = false; audio.currentTime = +plek.value; });

  // Tik op een alinea (als je aan het luisteren bent): daar verder voorlezen.
  document.querySelector("article").addEventListener("click", (e) => {
    if (!actief || e.target.closest("a, button, input")) return;
    if (window.getSelection && String(window.getSelection()).length) return;
    const el = e.target.closest("[data-t]");
    if (el) start(+el.dataset.t);
  });

  function markeer() {
    const t = audio.currentTime;
    let nu = null;
    for (const b of blokken) { if (b.t <= t + 0.05) nu = b; else break; }
    if (nu === huidig) return;
    huidig && huidig.el.classList.remove("nu");
    huidig = nu;
    if (nu && actief) nu.el.classList.add("nu");
  }

  let laatsteBewaar = 0;
  audio.addEventListener("timeupdate", () => {
    if (!schuift) { plek.value = Math.floor(audio.currentTime); tijdTekst.textContent = mmss(audio.currentTime) + " / " + mmss(duur()); }
    markeer();
    if (Date.now() - laatsteBewaar > 4000) { laatsteBewaar = Date.now(); bewaar(); }
    if ("mediaSession" in navigator && navigator.mediaSession.setPositionState && isFinite(audio.duration)) {
      try { navigator.mediaSession.setPositionState({ duration: audio.duration, position: audio.currentTime, playbackRate: audio.playbackRate }); } catch (e) {}
    }
  });
  audio.addEventListener("loadedmetadata", () => { plek.max = Math.floor(duur()); tijdTekst.textContent = mmss(audio.currentTime) + " / " + mmss(duur()); });
  audio.addEventListener("play", () => { speel.textContent = "❚❚"; speel.setAttribute("aria-label", "Pauze"); toonKnop(); });
  audio.addEventListener("pause", () => { speel.textContent = "▶"; speel.setAttribute("aria-label", "Afspelen"); bewaar(); toonKnop(); });
  audio.addEventListener("ended", () => { localStorage.removeItem(SLEUTEL); toonKnop(); });
  window.addEventListener("pagehide", bewaar);
  document.addEventListener("visibilitychange", () => { if (document.hidden) bewaar(); });

  // Bediening vanaf het vergrendelscherm, de koptelefoon of de auto.
  if ("mediaSession" in navigator) {
    const beeld = speler.dataset.beeld ? new URL(speler.dataset.beeld, location.href).href : "";
    navigator.mediaSession.metadata = new MediaMetadata({
      title: speler.dataset.titel, artist: "Mythen · " + speler.dataset.mythologie, album: "Mythen",
      artwork: beeld ? [{ src: beeld, sizes: "1400x788", type: "image/jpeg" }] : [],
    });
    const zet = (actie, fn) => { try { navigator.mediaSession.setActionHandler(actie, fn); } catch (e) {} };
    zet("play", () => start());
    zet("pause", () => audio.pause());
    zet("seekbackward", (d) => { audio.currentTime = Math.max(0, audio.currentTime - (d.seekOffset || 15)); });
    zet("seekforward", (d) => { audio.currentTime = Math.min(duur(), audio.currentTime + (d.seekOffset || 30)); });
    zet("seekto", (d) => { audio.currentTime = d.seekTime; });
  }

  // Was je hier al aan het luisteren? Dan staat de speler meteen klaar.
  if (bewaard() > 5) { activeer(); plek.value = bewaard(); tijdTekst.textContent = mmss(bewaard()) + " / " + mmss(duur()); }
})();
