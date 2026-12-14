import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import PinApp from "./PinApp";
import SpriteApp from "./SpriteApp";
import SpritePanelApp from "./SpritePanelApp";
import "./styles.css";
import "./workspace.css";

const params = new URLSearchParams(window.location.search);
const spriteMode = params.get("sprite") === "1";
const pinMode = params.get("pin") === "1";
const spritePanelMode = params.get("spritepanel") === "1";

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    {pinMode ? <PinApp />
      : spritePanelMode ? <SpritePanelApp />
        : spriteMode ? <SpriteApp />
          : <App />}
  </React.StrictMode>,
);
