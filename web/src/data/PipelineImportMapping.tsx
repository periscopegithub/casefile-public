import { useState } from "react";
import { DatasetMappingForm } from "./DatasetMappingForm";
import type { DatasetMappingFormProps } from "./DatasetMappingForm";
import { PipelineEditor } from "./PipelineEditor";
import type { PipelineSelection } from "./PipelineEditor";
import type { PipelineRef } from "./pipelineContracts";
import { inspectPipeline } from "./pipelineState";

type PipelineImportMappingProps = Omit<DatasetMappingFormProps, "onPreview"> & {
  readonly onPreview: (mappingVersion: number, pipeline: PipelineRef | null) => void;
  readonly initialPipeline?: PipelineRef | null | undefined;
};

export function PipelineImportMapping(props: PipelineImportMappingProps) {
  return <PipelineImportMappingScope key={JSON.stringify([props.dataset.id, props.upload.id, props.initialMappingVersion,
    props.initialPipeline])} {...props} />;
}

function PipelineImportMappingScope({ onPreview, initialMappingVersion, initialPipeline, ...props }: PipelineImportMappingProps) {
  const [selection, setSelection] = useState<PipelineSelection>(
    { pipelineId: initialPipeline?.pipeline_id ?? "", version: null, ready: true });
  const analysis = inspectPipeline(props.upload.fields, selection.version?.steps ?? [], props.dataset.kind);
  const pipeline = selection.version ? { pipeline_id: selection.version.pipeline_id, version: selection.version.version } : null;
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-3">
        <h3 className="text-base font-semibold">2. Transform (optional)</h3>
        <PipelineEditor datasetId={props.dataset.id} datasetKind={props.dataset.kind} fields={props.upload.fields}
          busy={props.busy} onSelection={setSelection} initialPipeline={initialPipeline} />
      </div>
      <DatasetMappingForm key={JSON.stringify([props.upload.id, pipeline])} {...props} pipelineFields={analysis.fields}
        consumedFields={analysis.consumed} initialMappingVersion={initialMappingVersion}
        pipelineReady={selection.ready && !analysis.problems.length}
        onPreview={mappingVersion => onPreview(mappingVersion, pipeline)} />
    </div>
  );
}
