// Search caps of Settings > Search (search_limits.py in Python): the line with the number of matches left out by a
// cap. 0 shows all matches. Plain functions, tested in node.
// Exports: moreOf, moreText.

/** The number of matches left out by the caps. `more` in the answer is a count or {kind: count}, and a missing `more`
 *  is 0. */
export function moreOf(answer) {
  const more = answer && answer.more;
  if (typeof more === "number") return more;
  return more ? Object.values(more).reduce((sum, n) => sum + n, 0) : 0;
}

/** "12 more matches not shown. Typing more narrows the list.", or "" without left out matches. With an empty search
 *  box (`typed` false) the line ends "Typing narrows the list." */
export function moreText(more, typed = true) {
  if (!(more > 0)) return "";
  return `${more} more ${more === 1 ? "match" : "matches"} not shown. Typing ${typed ? "more " : ""}narrows the list.`;
}
