// Build-time deploy marker. Vite replaces `__GIT_SHA__` at build time
// (see vite.config.ts `define`). Compare with GET /api/version `sha` to
// verify the served JS matches the deployed backend commit — a mismatch
// (e.g. prod JS hash BnNm3v-L vs local CMj7UZkg) means the CDN is stale.
declare const __GIT_SHA__: string | undefined;

export const BUILD_SHA: string =
  typeof __GIT_SHA__ !== "undefined" ? __GIT_SHA__ : "dev";
