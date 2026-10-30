// The imagery a check saw: check_result.image_source and image_gsd_m (#178, after API 1.3.2; the event's extra
// fields, so read loosely until the generated types name them).
export function imageOf(c: object): { source: string | null; gsd: number | null } {
  const x = c as { image_source?: string | null; image_gsd_m?: number | null };
  return { source: x.image_source ?? null, gsd: x.image_gsd_m ?? null };
}
