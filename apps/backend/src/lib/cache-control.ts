/**
 * Cache-Control for an API answer a browser may briefly reuse.
 *
 * Always "private", never "public". The API sits behind CloudFront, which
 * stores what the API marks public and leaves the query string out of its
 * cache key. A public answer to /api/billing/catalog?country=IN was therefore
 * served for every country, so buyers could not switch country, and the
 * Grade 1 leaderboard was served to every grade. A browser keys its own cache
 * on the full URL, so "private" keeps the speed-up without mixing answers.
 */
export function browserCache(seconds: number, staleSeconds = 0): string {
  return `private, max-age=${seconds}${staleSeconds > 0 ? `, stale-while-revalidate=${staleSeconds}` : ""}`;
}
