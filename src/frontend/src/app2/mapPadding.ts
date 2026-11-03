// Where the map may fit places: clear of anything the frame floats over it (Shell's chat and results cards). MapPane
// reads it; Shell provides it on wide screens.
import { createContext } from "react";
import type { PaddingOptions } from "maplibre-gl";

export const MAP_PADDING: PaddingOptions = { top: 48, bottom: 48, left: 48, right: 48 };
export const MapPadding = createContext<PaddingOptions>(MAP_PADDING);
