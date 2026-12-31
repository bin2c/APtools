import { StrictMode, Suspense, lazy } from "react";
import { createRoot } from "react-dom/client";
import "@/styles/index.css";
import "@/locale/display";

const App = lazy(() => import("./App"));
const TaskHudOverlay = lazy(() =>
  import("@/modules/hud/TaskHudOverlay").then(m => ({ default: m.TaskHudOverlay })),
);
const MapOverlayView = lazy(() =>
  import("@/modules/map/MapOverlayView").then(m => ({ default: m.MapOverlayView })),
);

const hash = typeof window !== "undefined" ? window.location.hash : "";
const isTaskHudWindow = hash.startsWith("#/task-hud");
const isMapOverlayWindow = hash.startsWith("#/map-overlay");

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Suspense fallback={null}>
      {isTaskHudWindow ? <TaskHudOverlay /> : isMapOverlayWindow ? <MapOverlayView /> : <App />}
    </Suspense>
  </StrictMode>,
);
