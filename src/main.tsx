import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@/styles/index.css";
import App from "./App";
import { TaskHudOverlay } from "@/modules/hud/TaskHudOverlay";
import { MapOverlayView } from "@/modules/map/MapOverlayView";

const hash = typeof window !== "undefined" ? window.location.hash : "";
const isTaskHudWindow = hash.startsWith("#/task-hud");
const isMapOverlayWindow = hash.startsWith("#/map-overlay");

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {isTaskHudWindow ? (
      <TaskHudOverlay />
    ) : isMapOverlayWindow ? (
      <MapOverlayView />
    ) : (
      <App />
    )}
  </StrictMode>,
);
