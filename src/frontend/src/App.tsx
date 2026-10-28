import { createBrowserRouter, Navigate, RouterProvider } from "react-router";
import Invite from "./pages/Invite";
import Try from "./pages/Try";

// The app screen (and MapLibre, most of the bundle) loads only when it is opened, so "/" and "/try" stay light.
const app = async () => ({ Component: (await import("./pages/AppPage")).default });
const users = async () => ({ Component: (await import("./pages/Users")).default });

// No landing page: "/" is the sign-in screen, which goes straight on to /app when already signed in.
const router = createBrowserRouter([
  { path: "/", element: <Try /> },
  { path: "/try", element: <Try /> },
  { path: "/invite/:token", element: <Invite /> },
  { path: "/app", lazy: app },
  { path: "/app/users", lazy: users },
  { path: "/app/c/:conversationId", lazy: app },
  { path: "*", element: <Navigate to="/" replace /> },
]);

export default function App() {
  return <RouterProvider router={router} />;
}
