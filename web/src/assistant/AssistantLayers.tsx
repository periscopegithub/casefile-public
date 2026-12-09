import {createContext, useContext, useEffect, useRef, useState} from "react";
import type {ComponentPropsWithRef} from "react";

export type AssistantLayerKind = "menu" | "preview" | "sidebar" | "source";
type Layer = {readonly kind: AssistantLayerKind; readonly close: () => void};
type LayerStack = {readonly register: (layer: Layer) => void; readonly unregister: (layer: Layer) => void; readonly top: () => Layer | undefined};
function layerStack(): LayerStack {
  const layers: Layer[] = [];
  function unregister(layer: Layer) {const index = layers.indexOf(layer); if (index >= 0) layers.splice(index, 1);}
  return {register: layer => {unregister(layer); layers.push(layer);}, unregister, top: () => layers.at(-1)};
}
const Layers = createContext<LayerStack | null>(null);
type Props = Omit<ComponentPropsWithRef<"section">, "onKeyDown" | "onClose"> & {
  readonly onClose?: (() => void) | undefined;
};

export function AssistantLayers({children, onClose, hidden, ...props}: Props) {
  const [layers] = useState(layerStack);
  return <Layers.Provider value={layers}>
    <section {...props} hidden={hidden} onKeyDown={event => {
      if (hidden || event.defaultPrevented || event.key !== "Escape" || event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
      const close = layers.top()?.close ?? onClose;
      if (!close) return;
      event.preventDefault(); event.stopPropagation(); close();
    }}>{children}</section>
  </Layers.Provider>;
}

export function useAssistantLayer(kind: AssistantLayerKind, close: (() => void) | undefined): () => void {
  const layers = useContext(Layers);
  const latest = useRef(close); latest.current = close;
  const layer = useRef<Layer | null>(null);
  const active = close !== undefined;
  useEffect(() => {
    if (!layers || !active) return;
    const opened: Layer = {kind, close: () => latest.current?.()};
    layer.current = opened; layers.register(opened);
    return () => {layers.unregister(opened); layer.current = null;};
  }, [layers, kind, active]);
  return () => {if (layers && layer.current) layers.register(layer.current);};
}
