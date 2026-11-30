/* Ana sayfa: kayıp sayısını veriden hesaplayıp cümleye yerleştirir. */
(() => {
  "use strict";
  const MESEM_SINCE = 2023; // MESEM'in genişletildiği yıl
  // Bilinen en az sayı. Kayıplarımız listesinde MESEM'li olarak işaretlenen çocuk sayısı bundan az
  // kalabiliyor (her çocuğun MESEM bilgisine ulaşılamıyor); liste bunu geçerse listedeki sayı gösterilir.
  const MESEM_KNOWN_MIN = 38;
  const el = document.querySelector("[data-toll]");
  const years = window.MG_DATA?.kayiplar?.yillar;
  if (!el || !Array.isArray(years)) return;

  const listed = years
    .filter((y) => y.yil >= MESEM_SINCE)
    .reduce((sum, y) => sum + y.kisiler.filter((k) => k.mesem).length, 0);
  const count = Math.max(listed, MESEM_KNOWN_MIN);
  if (!count) return;

  el.innerHTML = `${MESEM_SINCE}'ten bu yana en az <span class="n">${count}</span> MESEM'li arkadaşımız iş cinayetinde hayatını kaybetti.`;
})();
