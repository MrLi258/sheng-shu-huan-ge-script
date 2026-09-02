import {ReactFlow,Background,Controls,type ReactFlowProps} from '@xyflow/react';
import {workflowNodeTypes,workflowEdgeTypes} from './workflowGraph';

/** All workflow views share rendering and styling; callers supply interaction only. */
export function WorkflowCanvas({children,...props}:ReactFlowProps){
  return <ReactFlow minZoom={.05} nodesConnectable={false} deleteKeyCode={null} {...props} nodeTypes={workflowNodeTypes} edgeTypes={workflowEdgeTypes}>
    <Background color="var(--canvas-grid)" gap={24} size={.65}/><Controls/>{children}
  </ReactFlow>;
}
