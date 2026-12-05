const NODE_POSITIONS = {
  "api-gateway": { x: 110, y: 115 },
  "orders-api": { x: 320, y: 115 },
  "redis-cache": { x: 540, y: 55 },
  "postgres-db": { x: 540, y: 175 },
};

const STATUS_COLORS = {
  healthy: { stroke: "#10b981", fill: "rgba(16, 185, 129, 0.12)", text: "#34d399" },
  degraded: { stroke: "#f59e0b", fill: "rgba(245, 158, 11, 0.14)", text: "#fbbf24" },
  critical: { stroke: "#ef4444", fill: "rgba(239, 68, 68, 0.18)", text: "#f87171" },
};

export default function TopologyGraph({ services, edges, selectedId, onSelect, rootServiceId }) {
  const svcMap = Object.fromEntries(services.map((s) => [s.id, s]));

  return (
    <div className="topology-wrap">
      <svg viewBox="0 0 680 230" className="topology-svg" role="img" aria-label="Service Dependency Graph">
        <defs>
          <marker id="arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M 0 1 L 10 5 L 0 9 z" fill="#475569" />
          </marker>
          <marker id="arrow-hot" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M 0 1 L 10 5 L 0 9 z" fill="#ef4444" />
          </marker>
        </defs>

        {edges.map((edge, idx) => {
          const from = NODE_POSITIONS[edge.from];
          const to = NODE_POSITIONS[edge.to];
          if (!from || !to) return null;
          const targetSvc = svcMap[edge.to];
          const isHot = targetSvc && targetSvc.status !== "healthy";
          return (
            <line
              key={idx}
              x1={from.x + 68}
              y1={from.y}
              x2={to.x - 74}
              y2={to.y}
              stroke={isHot ? "#ef4444" : "#334155"}
              strokeWidth={isHot ? "2.5" : "1.8"}
              strokeDasharray={isHot ? "6 4" : undefined}
              markerEnd={isHot ? "url(#arrow-hot)" : "url(#arrow)"}
            />
          );
        })}

        {services.map((svc) => {
          const pos = NODE_POSITIONS[svc.id];
          if (!pos) return null;
          const palette = STATUS_COLORS[svc.status] || STATUS_COLORS.healthy;
          const isSelected = selectedId === svc.id;
          const isRoot = rootServiceId === svc.id;

          return (
            <g
              key={svc.id}
              transform={`translate(${pos.x - 68}, ${pos.y - 34})`}
              onClick={() => onSelect(svc.id)}
              style={{ cursor: "pointer" }}
            >
              <rect
                width="136"
                height="68"
                rx="10"
                fill={palette.fill}
                stroke={isSelected ? "#38bdf8" : palette.stroke}
                strokeWidth={isSelected || isRoot ? "2.5" : "1.5"}
              />
              <text x="12" y="22" fill="#f8fafc" fontSize="12" fontWeight="700">
                {svc.name}
              </text>
              <text x="12" y="38" fill={palette.text} fontSize="10.5" fontWeight="600">
                {svc.status.toUpperCase()} · {svc.metrics.latency_ms}ms
              </text>
              <text x="12" y="54" fill="#94a3b8" fontSize="10">
                CPU {svc.metrics.cpu_percent}% · Err {svc.metrics.error_rate_percent}%
              </text>
              {isRoot && (
                <rect x="92" y="-9" width="46" height="16" rx="8" fill="#ef4444" />
              )}
              {isRoot && (
                <text x="115" y="2" textAnchor="middle" fill="#fff" fontSize="8.5" fontWeight="700">
                  ROOT
                </text>
              )}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

