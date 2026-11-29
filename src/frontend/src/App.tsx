import { createBrowserRouter, Navigate, RouterProvider } from "react-router";
import Invite from "./pages/Invite";
import Try from "./pages/Try";
import Verify from "./pages/Verify";

// The app screen (and MapLibre, most of the bundle) loads only when it is opened, so "/" and "/try" stay light.
const app = async () => ({ Component: (await import("./pages/AppPage")).default });
// /app2: the search agent v2 app (01-final-proposal "The app"), beside /app until the cutover (P50).
const app2 = async () => ({ Component: (await import("./pages/App2Page")).default });
// /assessor: assessor mode (Massachusetts property changes, docs/assessor/CONTRACT.md), its own lazy chunk.
const assessor = async () => ({ Component: (await import("./assessor/AssessorPage")).default });
const users = async () => ({ Component: (await import("./pages/Users")).default });

// No landing page: "/" is the sign-in screen, which goes straight on to /app when already signed in.
const router = createBrowserRouter([
  { path: "/", element: <Try /> },
  { path: "/try", element: <Try /> },
  { path: "/invite/:token", element: <Invite /> },
  { path: "/verify/:token", element: <Verify /> },
  { path: "/app", lazy: app },
  { path: "/app/users", lazy: users },
  { path: "/app/c/:conversationId", lazy: app },
  { path: "/app2", lazy: app2 },
  { path: "/app2/c/:chatId", lazy: app2 },
  { path: "/assessor", lazy: assessor },
  { path: "/assessor/p/:id", lazy: assessor },
  { path: "*", element: <Navigate to="/" replace /> },
]);

export default function App() {
  return <RouterProvider router={router} />;
}
