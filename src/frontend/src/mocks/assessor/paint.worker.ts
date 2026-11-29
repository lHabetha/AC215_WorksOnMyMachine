// Paints the mock photos off the main thread, so mock mode scrolls and zooms as smoothly as the real app would.
import { paintPhoto, type Year } from "./paint";
import type { Scene } from "./scene";

const port = self as unknown as Worker;
port.addEventListener("message", (e: MessageEvent<{ id: number; scene: Scene; year: Year }>) => {
  const { id, scene, year } = e.data;
  paintPhoto(scene, year)
    .then((blob) => port.postMessage({ id, blob }))
    .catch(() => port.postMessage({ id, blob: null }));
});
