// Bundle version vs the server's (/health "version", both the image's git sha). "dev", "mock" or unset never count.
export const real = (v: string | null | undefined): v is string => !!v && v !== "dev" && v !== "mock";

/** True when both versions are known and differ: the page runs an older app than the server. */
export const isNewVersion = (bundle: string | undefined, server: string | null | undefined) =>
  real(bundle) && real(server) && bundle !== server;
