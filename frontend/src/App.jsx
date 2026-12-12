import { useState, useEffect } from "react";
import AuraHUD from "./AuraHUD";
import Workspace from "./Workspace";

export default function App() {
  const [surface, setSurface] = useState("hud");
  const [visible, setVisible] = useState("hud");
  const [phase, setPhase] = useState("in"); // in | out

  const switchSurface = (next) => {
    if (next === visible && phase==="in") return;
    setPhase("out");
    setTimeout(()=>{
      setVisible(next);
      setSurface(next);
      setPhase("in");
    }, 180);
  };

  return (
    <div style={{ opacity: phase==="in"?1:0, transform: phase==="in"? "translateY(0)":"translateY(6px)", transition:"opacity 180ms ease, transform 180ms ease" }}>
      {visible === "workspace" ? <Workspace onReturn={() => switchSurface("hud")} /> : <AuraHUD onSwap={() => switchSurface("workspace")} />}
      <style>{`@keyframes aura-swap-fade{from{opacity:0}to{opacity:1}}`}</style>
    </div>
  );
}
