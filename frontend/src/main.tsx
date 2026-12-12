import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router-dom";
import "./index.css";
import App from "./App";
import Phone from "./pages/Phone";
import Dashboard from "./pages/Dashboard";
import Languages from "./pages/Languages";

const router = createBrowserRouter([
  { path: "/", element: <App />, children: [
    { index: true, element: <Phone /> },
    { path: "dashboard", element: <Dashboard /> },
    { path: "languages", element: <Languages /> },
  ]},
]);

createRoot(document.getElementById("root")!).render(
  <StrictMode><RouterProvider router={router} /></StrictMode>,
);
