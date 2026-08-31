import {ReactFlow,Background,Controls,type ReactFlowProps} from '@xyflow/react';
import {workflowNodeTypes,workflowEdgeTypes} from './workflowGraph';

/** All workflow views share rendering and styling; callers supply interaction only. */
export function WorkflowCanvas({children,...props}:ReactFlowProps){
  return <ReactFlow minZoom={.05} nodesConnectable={false} {...props} nodeTypes={workflowNodeTypes} edgeTypes={workflowEdgeTypes}>
    <Background color="#344154" gap={24} size={.65}/><Controls/>{children}
  </ReactFlow>;
}
