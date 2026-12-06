import type { RadarScores } from "@/lib/api";

interface RadarChartProps {
  scores: RadarScores;
}

const AXES: Array<{ key: keyof RadarScores; label: string }> = [
  { key: "listening", label: "听力" },
  { key: "speaking", label: "口语" },
  { key: "vocabulary", label: "词汇" },
  { key: "grammar", label: "语法" },
  { key: "pragmatics", label: "语用" },
];

export function RadarChart({ scores }: RadarChartProps) {
  const size = 240;
  const cx = size / 2;
  const cy = size / 2;
  const maxRadius = 78;
  const levels = [25, 50, 75, 100];

  const pointAt = (index: number, ratio: number) => {
    const angle = -Math.PI / 2 + (index * 2 * Math.PI) / AXES.length;
    return {
      x: cx + Math.cos(angle) * maxRadius * ratio,
      y: cy + Math.sin(angle) * maxRadius * ratio,
    };
  };

  const dataPoints = AXES.map((axis, idx) => {
    const val = Math.max(0, Math.min(100, scores[axis.key]));
    return pointAt(idx, val / 100);
  });

  const polygonPoints = dataPoints
    .map((pt) => `${pt.x.toFixed(1)},${pt.y.toFixed(1)}`)
    .join(" ");

  return (
    <svg
      viewBox={`0 0 ${size} ${size}`}
      className="h-56 w-56 shrink-0"
      role="img"
      aria-label="初始能力雷达图"
    >
      {levels.map((level) => {
        const ring = AXES.map((_, idx) => {
          const pt = pointAt(idx, level / 100);
          return `${pt.x.toFixed(1)},${pt.y.toFixed(1)}`;
        }).join(" ");
        return (
          <polygon
            key={level}
            points={ring}
            fill="none"
            stroke="#e6e2da"
            strokeWidth="1"
          />
        );
      })}

      {AXES.map((axis, idx) => {
        const edge = pointAt(idx, 1);
        const labelPos = pointAt(idx, 1.26);
        const val = Math.round(scores[axis.key]);
        return (
          <g key={axis.key}>
            <line
              x1={cx}
              y1={cy}
              x2={edge.x}
              y2={edge.y}
              stroke="#e6e2da"
              strokeWidth="1"
            />
            <text
              x={labelPos.x}
              y={labelPos.y}
              textAnchor="middle"
              dominantBaseline="middle"
              className="fill-stone-700 text-[11px] font-medium"
            >
              {axis.label} {val}
            </text>
          </g>
        );
      })}

      <polygon
        points={polygonPoints}
        fill="rgba(41, 37, 36, 0.16)"
        stroke="#292524"
        strokeWidth="2"
      />

      {dataPoints.map((pt, idx) => (
        <circle key={AXES[idx].key} cx={pt.x} cy={pt.y} r="3.5" fill="#292524" />
      ))}
    </svg>
  );
}
