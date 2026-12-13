import { useEffect, useRef } from "react";
import Plotly from "plotly.js-dist-min";

const FONT = { family: "Inter Variable, Inter, system-ui, sans-serif", size: 12, color: "#ecc0b7" };

export default function Plot({ data, layout, height = 320, onPointClick }: {
  data: Plotly.Data[];
  layout?: Partial<Plotly.Layout>;
  height?: number;
  onPointClick?: (customdata: unknown) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const handler = useRef(onPointClick);
  handler.current = onPointClick;

  useEffect(() => {
    const el = ref.current!;
    Plotly.react(el, data, {
      height,
      margin: { l: 64, r: 16, t: 12, b: 44 },
      font: FONT,
      paper_bgcolor: "rgba(0,0,0,0)",
      plot_bgcolor: "rgba(0,0,0,0)",
      legend: { orientation: "h", y: 1.12, x: 0 },
      hoverlabel: { bgcolor: "#1a0805", bordercolor: "#5a2a1f", font: { color: "#f2e3e0" } },
      ...layout,
    }, { displayModeBar: false, responsive: true });
    const plot = el as unknown as Plotly.PlotlyHTMLElement;
    plot.removeAllListeners?.("plotly_click");
    plot.on("plotly_click", (e) => handler.current?.(e.points[0]?.customdata));
  }, [data, layout, height]);

  useEffect(() => () => { if (ref.current) Plotly.purge(ref.current); }, []);
  return <div ref={ref} className="plot" style={{ height }} />;
}
