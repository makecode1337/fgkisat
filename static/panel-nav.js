/* The venue panel where it covers the whole window (a phone): a course first, then its
 * competitions, then one competition, each on its own.
 * No DOM access, so the same file runs in the browser and in Node tests (tests/js/panel-nav.test.js).
 *
 * The navigation is a stack of levels. The panel shows the top one, and Back takes it off:
 *   { level: "courses" }        the venue's courses to choose from
 *   { level: "list", course }   the competitions on one course, or on all of them (course ALL)
 *   { level: "detail", id }     one competition
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory(require("./venues.js"));
  else root.PanelNav = factory(root.Venues);
})(typeof self !== "undefined" ? self : this, function (Venues) {
  "use strict";

  // The course of a list that holds all of the venue's competitions. Course names are strings
  // ("" for a course Metrix does not name), and the stack must stay plain data.
  const ALL = null;

  // The level a venue opens on from its marker.
  function start(venue) {
    if (venue.courses.length > 1) return [{ level: "courses" }];
    if (venue.items.length > 1) return [{ level: "list", course: ALL }];
    return [{ level: "detail", id: venue.items[0].id }];
  }

  // The competitions a list shows, in order of start (venue.items comes in that order). Which
  // course a competition is on is the venues' rule (Venues.courseOf).
  function listItems(venue, course) {
    if (course === ALL) return venue.items;
    return venue.items.filter((c) => Venues.courseOf(venue, c).name === course);
  }

  // A course chosen from the venue's courses. A course with one competition opens on it, as a
  // list of one would only be a step more.
  function chooseCourse(venue, stack, course) {
    const items = listItems(venue, course);
    if (items.length === 1) return [...stack, { level: "detail", id: items[0].id }];
    return [...stack, { level: "list", course: course }];
  }

  // "Kaikki kilpailut", above the courses.
  const chooseAll = (stack) => [...stack, { level: "list", course: ALL }];

  // A competition picked from a list.
  const pick = (stack, id) => [...stack, { level: "detail", id: id }];

  // One level up. An empty stack has nothing to show: the panel closes.
  const back = (stack) => stack.slice(0, -1);

  // A competition opened from the results or a shared link: it shows at once, on top of the
  // levels one would have come through, so that Back leads through them.
  function startAt(venue, id) {
    let stack = start(venue);
    const c = venue.items.find((x) => x.id === id);
    if (stack[0].level === "courses") stack = chooseCourse(venue, stack, Venues.courseOf(venue, c).name);
    if (stack[stack.length - 1].level === "list") stack = pick(stack, id);
    return stack;
  }

  // The stack after the competitions shown have changed (a filter or new data): the levels whose
  // course or competition still shows stay. With none left, the venue opens as from its marker.
  function keep(venue, stack) {
    const shows = (level) => {
      if (level.level === "detail") return venue.items.some((c) => c.id === level.id);
      if (level.level === "list") return listItems(venue, level.course).length > 0;
      return venue.courses.length > 1;
    };
    const kept = stack.filter(shows);
    return kept.length ? kept : start(venue);
  }

  // The venue's courses to choose from, busiest first, each with the competition that comes next.
  const courseRows = (venue) => venue.courses.map((k) => ({ ...k, next: listItems(venue, k.name)[0] }));

  return {
    ALL: ALL,
    start: start,
    startAt: startAt,
    chooseCourse: chooseCourse,
    chooseAll: chooseAll,
    pick: pick,
    back: back,
    keep: keep,
    listItems: listItems,
    courseRows: courseRows,
  };
});
