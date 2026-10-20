import { createBrowserRouter, Navigate, RouterProvider } from "react-router";
import Landing from "./pages/Landing";
import Try from "./pages/Try";

// The app screen (and MapLibre, most of the bundle) loads only when it is opened, so "/" and "/try" stay light.
const app = async () => ({ Component: (await import("./pages/AppPage")).default });

const router = createBrowserRouter([
  { path: "/", element: <Landing /> },
  { path: "/try", element: <Try /> },
  { path: "/app", lazy: app },
  { path: "/app/c/:conversationId", lazy: app },
  { path: "*", element: <Navigate to="/" replace /> },
]);

export default function App() {
  return <RouterProvider router={router} />;
}
