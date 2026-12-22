// The front page's pace demo: lights the transcript's words up at the chosen speed, counted
// the NCRA way (1.4 syllables = 1 word). Without JavaScript the transcript is just text.
(() => {
  const words = [...document.querySelectorAll("#testimony span")];
  const form = document.getElementById("pace");
  const button = document.getElementById("run");
  const said = document.getElementById("said");
  const ends = []; // how many syllables have gone by at the end of each word
  let total = 0;
  for (const w of words) ends.push((total += Number(w.dataset.s)));
  let frame = 0;
  form.hidden = false;

  const speed = () => Number(form.elements.wpm.value);
  const seconds = () => (total / 1.4 / speed()) * 60;

  function clear() {
    cancelAnimationFrame(frame);
    frame = 0;
    for (const w of words) w.className = "";
    button.textContent = "Show the pace";
  }

  function start() {
    clear();
    button.textContent = "Stop";
    said.textContent = "Reading at " + speed() + " words a minute…";
    const began = performance.now();
    const perSecond = total / seconds();
    let next = 0;
    const step = (now) => {
      const gone = ((now - began) / 1000) * perSecond;
      while (next < words.length && ends[next] <= gone) words[next++].className = "done";
      if (next < words.length) {
        words[next].className = "now";
        frame = requestAnimationFrame(step);
      } else {
        frame = 0;
        button.textContent = "Show it again";
        said.textContent = Math.round(total / 1.4) + " words in " + Math.round(seconds()) +
          " seconds: " + speed() + " words a minute, without pauses.";
      }
    };
    frame = requestAnimationFrame(step);
  }

  button.addEventListener("click", () => {
    if (!frame) return start();
    clear();
    said.textContent = "Stopped.";
  });
  form.addEventListener("change", () => frame && start());
  form.addEventListener("submit", (e) => e.preventDefault());
})();
