/* The ready-made date ranges of the "Ajankohta" menu, shortest first and named by their dates.
 * No DOM access, so the same file runs in the browser and in Node tests (tests/js/date-presets.test.js).
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory(require("./core.js"));
  else root.DatePresets = factory(root.Core);
})(typeof self !== "undefined" ? self : this, function (Core) {
  "use strict";

  const MONTHS = [
    "Tammikuu", "Helmikuu", "Maaliskuu", "Huhtikuu", "Toukokuu", "Kesäkuu",
    "Heinäkuu", "Elokuu", "Syyskuu", "Lokakuu", "Marraskuu", "Joulukuu",
  ];

  const iso = Core.isoDay;
  const addDays = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);

  const dayMonth = (d) => `${d.getDate()}.${d.getMonth() + 1}.`;
  // "12.–13.12.", "31.7.–1.8." across months, or "13.12." for one day
  function dayRange(from, to) {
    if (iso(from) === iso(to)) return dayMonth(from);
    return `${from.getMonth() === to.getMonth() ? `${from.getDate()}.` : dayMonth(from)}–${dayMonth(to)}`;
  }

  const preset = (id, label, from, to, weekends = false) => ({ id, label, from: iso(from), to: iso(to), weekends });

  // `today` is a local date; `all` ({from, to}, YYYY-MM-DD) the dates the data covers.
  function list(today, all) {
    const dow = today.getDay(); // 0 = Sunday, 6 = Saturday
    // The coming weekend, Saturday to Sunday; from today on if it is the weekend already.
    const sat = dow === 0 ? addDays(today, -1) : addDays(today, 6 - dow);
    const weekendFrom = dow === 0 || dow === 6 ? today : sat;
    const sun = addDays(sat, 1);
    const nextSat = addDays(sat, 7);
    const nextSun = addDays(sat, 8);
    const monthEnd = new Date(today.getFullYear(), today.getMonth() + 1, 0);
    const nextFirst = new Date(today.getFullYear(), today.getMonth() + 1, 1);
    const nextLast = new Date(today.getFullYear(), today.getMonth() + 2, 0);
    const nextMonth = MONTHS[nextFirst.getMonth()];
    return [
      preset("thisWeekend", `Viikonloppu ${dayRange(weekendFrom, sun)}`, weekendFrom, sun),
      preset("nextWeekend", `Viikonloppu ${dayRange(nextSat, nextSun)}`, nextSat, nextSun),
      preset("next7", "Seuraavat 7 päivää", today, addDays(today, 6)),
      preset("thisMonth", MONTHS[today.getMonth()], today, monthEnd),
      preset("nextMonth", nextMonth, nextFirst, nextLast),
      preset("nextMonthWeekends", `${nextMonth}n viikonloput`, nextFirst, nextLast, true),
      preset("next3m", "Seuraavat 3 kuukautta", today, new Date(today.getFullYear(), today.getMonth() + 3, today.getDate())),
      { id: "all", label: "Kaikki", from: all.from, to: all.to, weekends: false },
    ];
  }

  return { list: list };
});
