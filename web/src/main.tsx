import "./invitationBootstrap";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { OntographApp } from "./shell/OntographApp";
import "./styles/app.css";

const root = document.getElementById("root");
if (root)
  createRoot(root).render(
    <StrictMode>
      <OntographApp />
    </StrictMode>,
  );
