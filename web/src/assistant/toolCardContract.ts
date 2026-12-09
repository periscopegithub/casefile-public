import type * as React from 'react';
import type {AnalyticalReference} from './analyticalContracts';
import type {AnalyticalTrace} from './analyticalTrace';

export type ToolStep = AnalyticalTrace['tools'][number];
export type RecordedStep = {
  readonly input: ToolStep['call'];
  readonly references: readonly {readonly number: number; readonly reference: AnalyticalReference}[];
  readonly unresolvedCount: number;
  readonly outcome: ToolStep['outcome'];
  readonly refusal: string | null;
};
export type ToolCardProps = RecordedStep & {
  readonly runtime: Pick<typeof React, 'createElement' | 'Fragment'>;
  readonly onOpen: (reference: AnalyticalReference) => void;
  readonly onGraph: (id: string) => void;
  /** Offers a graph view on the user's click; the host checks it before the graph sees it. */
  readonly onShowOnGraph?: ((view: unknown) => void) | undefined;
};
export type ToolCardModule = {
  readonly plugin: string;
  readonly supportedToolVersions: readonly string[];
  readonly Card: React.ComponentType<ToolCardProps>;
};
