import {saveBlob, filenameFrom} from '../dashboard/download';
import {useDataRequest} from '../data/useDataRequest';
import {summarySourcePath} from '../insights/summaryApi';
import type {AnalyticalReference} from './analyticalContracts';
import {referenceRenderer} from './referenceRenderers';

export function ReferenceRecord({reference, onReference}: {
  readonly reference: AnalyticalReference; readonly onReference?: ((reference: AnalyticalReference) => void) | undefined;
}) {
  const downloads = useDataRequest();
  const Renderer = referenceRenderer(reference.kind);
  return <div className="assistant-record"><span className="assistant-record-tag">From the record</span>
    {downloads.error && <p className="error" role="alert">{downloads.error}</p>}
    <Renderer reference={reference} busy={downloads.busy} onReference={onReference ?? (() => {})}
      onDownload={source => void downloads.run(async client => {
        const result = await client.download(summarySourcePath(source));
        if (result) saveBlob(result.blob, filenameFrom(result.disposition, `${source.upload_id}-original`));
      })}/>
    {reference.kind !== 'evidence' && onReference && <button className="secondary" onClick={() => onReference(reference)}>Open source pane</button>}
  </div>;
}
