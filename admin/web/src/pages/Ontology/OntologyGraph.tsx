import * as React from "react";
import { Background, Controls, Handle, MarkerType, MiniMap, Position, ReactFlow, useEdgesState, useNodesState, type Connection, type Edge, type Node, type NodeProps } from "@xyflow/react";
import type { Domain, GraphData } from "@shared/types";
import { DOMAIN_FALLBACK_COLORS } from "@shared/lib/utils";

type EntityNodeData = { label: string; table: string; attributes: number; color: string; isCustom: boolean; secondary: string[]; selected?: boolean };

function EntityNode({ data, selected }: NodeProps<Node<EntityNodeData>>) {
  return (
    <div
      className="min-w-[170px] rounded-lg border bg-white px-3 py-2 shadow-sm transition-shadow"
      style={{ borderColor: selected ? data.color : "#e2e8f0", boxShadow: selected ? `0 0 0 2px ${data.color}33` : undefined, borderLeft: `4px solid ${data.color}` }}
    >
      <Handle type="target" position={Position.Left} className="!size-2 !border-white !bg-slate-400" />
      <div className="flex items-center gap-1.5">
        <span className="text-[12.5px] font-semibold text-slate-800">{data.label}</span>
        {data.isCustom && <span className="rounded bg-violet-100 px-1 text-[9px] font-semibold text-violet-700">CUSTOM</span>}
      </div>
      <div className="font-mono text-[10px] text-slate-400">{data.table}</div>
      <div className="text-[10px] text-slate-500">
        {data.attributes} attributes{data.secondary.length ? ` · also ${data.secondary.join(", ")}` : ""}
      </div>
      <Handle type="source" position={Position.Right} className="!size-2 !border-white !bg-slate-400" />
    </div>
  );
}

const nodeTypes = { entity: EntityNode };
const DOMAIN_ORDER = ["vulnerability", "soc", "third_party"];

function layout(graph: GraphData, domains: Record<string, Domain>): Node<EntityNodeData>[] {
  const groups: Record<string, GraphData["nodes"]> = {};
  graph.nodes.forEach((n) => (groups[n.domain] ??= []).push(n));
  const order = [...DOMAIN_ORDER.filter((d) => groups[d]), ...Object.keys(groups).filter((d) => !DOMAIN_ORDER.includes(d)).sort()];
  const out: Node<EntityNodeData>[] = [];
  let x0 = 0;
  order.forEach((d) => {
    const items = groups[d].slice().sort((a, b) => a.name.localeCompare(b.name));
    const cols = items.length > 5 ? 2 : 1;
    items.forEach((n, i) => {
      const col = i % cols;
      const row = Math.floor(i / cols);
      out.push({
        id: n.id,
        type: "entity",
        position: { x: x0 + col * 245, y: row * 125 + col * 45 },
        data: { label: n.name, table: n.table, attributes: n.attributes, color: domains[d]?.color || DOMAIN_FALLBACK_COLORS[d] || "#64748b", isCustom: n.is_custom, secondary: n.secondary_domains },
      });
    });
    x0 += cols * 245 + 110;
  });
  return out;
}

export function OntologyGraph({
  graph,
  domains,
  selectedEntity,
  selectedEdge,
  onSelectEntity,
  onSelectEdge,
  onConnect,
}: {
  graph: GraphData;
  domains: Record<string, Domain>;
  selectedEntity?: string | null;
  selectedEdge?: string | null;
  onSelectEntity: (key: string | null) => void;
  onSelectEdge: (id: string | null) => void;
  onConnect: (source: string, target: string) => void;
}) {
  const [nodes, setNodes, onNodesChange] = useNodesState<Node<EntityNodeData>>(layout(graph, domains));
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const positions = React.useRef<Record<string, { x: number; y: number }>>({});

  React.useEffect(() => {
    const laid = layout(graph, domains).map((n) => ({ ...n, position: positions.current[n.id] ?? n.position, selected: n.id === selectedEntity }));
    setNodes(laid);
  }, [graph, domains, selectedEntity, setNodes]);

  React.useEffect(() => {
    setEdges(
      graph.edges.map((e) => {
        const color = !e.active ? "#94a3b8" : !e.has_implementation ? "#dc2626" : e.is_custom ? "#7c3aed" : "#64748b";
        const sel = e.id === selectedEdge;
        return {
          id: e.id,
          source: e.source,
          target: e.target,
          label: e.name,
          labelStyle: { fontSize: 10, fontWeight: 600, fill: sel ? "#1d4ed8" : "#475569" },
          labelBgStyle: { fill: "#ffffff", fillOpacity: 0.9 },
          labelBgPadding: [4, 2] as [number, number],
          style: { stroke: sel ? "#1d4ed8" : color, strokeWidth: sel ? 2.5 : 1.5, strokeDasharray: e.active ? undefined : "5 4" },
          markerEnd: { type: MarkerType.ArrowClosed, color: sel ? "#1d4ed8" : color, width: 16, height: 16 },
          selected: sel,
        };
      }),
    );
  }, [graph, selectedEdge, setEdges]);

  return (
    <ReactFlow
      nodes={nodes}
      edges={edges}
      nodeTypes={nodeTypes}
      onNodesChange={onNodesChange}
      onNodeDragStop={(_, n) => (positions.current[n.id] = n.position)}
      onEdgesChange={onEdgesChange}
      onNodeClick={(_, n) => onSelectEntity(n.id)}
      onEdgeClick={(_, e) => onSelectEdge(e.id)}
      onPaneClick={() => {
        onSelectEntity(null);
        onSelectEdge(null);
      }}
      onConnect={(c: Connection) => c.source && c.target && onConnect(c.source, c.target)}
      fitView
      fitViewOptions={{ padding: 0.15 }}
      minZoom={0.2}
      proOptions={{ hideAttribution: true }}
    >
      <Background gap={20} color="#e2e8f0" />
      <Controls showInteractive={false} />
      <MiniMap pannable zoomable nodeColor={(n: any) => n.data?.color ?? "#94a3b8"} maskColor="rgba(241,245,249,0.6)" />
    </ReactFlow>
  );
}
