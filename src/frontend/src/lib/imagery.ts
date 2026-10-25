// Satellite imagery and check-by-eye links, as in the prototype (and earthgrep.links): every place can be looked at.
import { chipUrl } from "../api/client";

export const IMAGERY_TILES =
  "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}";
export const IMAGERY_CREDIT = "Imagery: Esri, Vantor, Earthstar Geographics, and the GIS User Community";

/** A static Esri World Imagery picture centred on the point, halfKm to each side. */
export function esriChip(lat: number, lon: number, halfKm = 0.5, size = 160) {
  const dlat = halfKm / 111.0;
  const dlon = halfKm / (111.0 * Math.cos((lat * Math.PI) / 180));
  const bbox = [lon - dlon, lat - dlat, lon + dlon, lat + dlat].map((v) => v.toFixed(6)).join(",");
  return (
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export" +
    `?bbox=${bbox}&bboxSR=4326&imageSR=4326&size=${size},${size}&format=png&f=image`
  );
}

/** The pictures of a place, best first: the aerial image the agent looked at when there is one, then the satellite
 * view. The satellite view is the fallback when the chip fails to load (expired, or the API could not reach Redis). */
export function placeImages(
  p: { lat: number; lon: number; check: { chipId: string | null } },
  halfKm: number,
  size: number,
): string[] {
  const satellite = esriChip(p.lat, p.lon, halfKm, size);
  return p.check.chipId ? [chipUrl(p.check.chipId), satellite] : [satellite];
}

export function gmapsUrl(lat: number, lon: number, altM = 3000) {
  const at = `${lat.toFixed(5)},${lon.toFixed(5)}`;
  return `https://www.google.com/maps/place/${at}/@${at},${altM}m/data=!3m1!1e3`;
}
