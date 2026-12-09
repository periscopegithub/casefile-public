import {Fragment, lazy, Suspense, type ReactNode} from 'react';

export type AnswerMarkdownProps = {
  readonly text: string;
  readonly reference?: (id: string) => ReactNode;
};

// The answer renderers keep their semantic class names (tests and tool cards select them); these styles theme them.
export const ANSWER_CLASSES = [
  'flex min-w-0 flex-col gap-3 text-sm text-foreground',
  '[&_h4]:text-xs [&_h4]:font-semibold [&_h4]:text-muted-foreground',
  '[&_.assistant-markdown]:min-w-0 [&_.assistant-markdown]:[overflow-wrap:anywhere] [&_.assistant-markdown]:leading-relaxed',
  '[&_.assistant-markdown-fallback]:whitespace-pre-wrap [&_.assistant-markdown_p]:my-1.5 [&_.assistant-markdown_p]:whitespace-normal',
  '[&_.assistant-markdown_h1]:mt-3 [&_.assistant-markdown_h1]:mb-1.5 [&_.assistant-markdown_h1]:text-lg [&_.assistant-markdown_h1]:font-semibold',
  '[&_.assistant-markdown_h2]:mt-3 [&_.assistant-markdown_h2]:mb-1.5 [&_.assistant-markdown_h2]:text-base [&_.assistant-markdown_h2]:font-semibold',
  '[&_.assistant-markdown_h3]:font-semibold [&_.assistant-markdown_ul]:list-disc [&_.assistant-markdown_ul]:pl-5',
  '[&_.assistant-markdown_ol]:list-decimal [&_.assistant-markdown_ol]:pl-5',
  '[&_.assistant-markdown_blockquote]:my-2 [&_.assistant-markdown_blockquote]:border [&_.assistant-markdown_blockquote]:border-dashed',
  '[&_.assistant-markdown_blockquote]:border-border [&_.assistant-markdown_blockquote]:p-2 [&_.assistant-markdown_blockquote]:text-muted-foreground',
  '[&_.assistant-markdown_pre]:overflow-x-auto [&_.assistant-markdown_pre]:rounded-md [&_.assistant-markdown_pre]:bg-muted/40',
  '[&_.assistant-markdown_pre]:p-2 [&_.assistant-markdown_code]:font-mono [&_.assistant-markdown_code]:text-xs',
  '[&_.assistant-table-scroll]:max-w-full [&_.assistant-table-scroll]:overflow-x-auto [&_.assistant-table-scroll_table]:w-full',
  '[&_.assistant-table-scroll_table]:border-collapse [&_.assistant-table-scroll_th]:border [&_.assistant-table-scroll_td]:border',
  '[&_.assistant-table-scroll_th]:border-border [&_.assistant-table-scroll_td]:border-border [&_.assistant-table-scroll_th]:p-1.5',
  '[&_.assistant-table-scroll_td]:p-1.5 [&_.assistant-table-scroll_th]:text-left',
  '[&_.assistant-external-link]:text-muted-foreground [&_.assistant-external-link]:underline [&_.assistant-external-link]:decoration-dashed',
  '[&_.assistant-model-note]:text-muted-foreground [&_.assistant-model-notes]:mt-3 [&_.assistant-model-notes]:border-t',
  '[&_.assistant-model-notes]:border-border [&_.assistant-model-notes]:pt-2 [&_.assistant-model-notes]:text-xs [&_.assistant-model-notes]:text-muted-foreground',
  '[&_.assistant-citation]:mx-0.5 [&_.assistant-citation]:inline-flex [&_.assistant-citation]:items-baseline [&_.assistant-citation]:gap-1',
  '[&_.assistant-citation]:rounded [&_.assistant-citation]:border [&_.assistant-citation]:border-border [&_.assistant-citation]:bg-card',
  '[&_.assistant-citation]:px-1 [&_.assistant-citation]:text-xs [&_.assistant-citation]:text-primary [&_.assistant-citation]:tabular-nums',
  '[&_.assistant-citation:hover]:bg-muted',
  "[&_.assistant-record]:border-l-[3px] [&_.assistant-record]:border-primary [&_.assistant-record]:pl-3 [&_.assistant-record]:[font-family:Georgia,'Times_New_Roman',serif]",
  '[&_.assistant-record]:tabular-nums [&_.assistant-record]:[overflow-wrap:anywhere] [&_.property-value]:whitespace-pre-wrap',
  '[&_.assistant-record_.property-value]:[font-family:inherit] [&_.assistant-record_.property-value]:tabular-nums [&_.assistant-record-tag]:block [&_.assistant-record-tag]:font-sans',
  '[&_.assistant-record-tag]:text-[11px] [&_.assistant-record-tag]:font-semibold [&_.assistant-record-tag]:text-muted-foreground',
  '[&_.assistant-sources]:rounded-md [&_.assistant-sources]:border [&_.assistant-sources]:border-border [&_.assistant-sources]:p-2',
  '[&_.assistant-sources>summary]:cursor-pointer [&_.assistant-sources>summary]:font-medium [&_.assistant-sources_section]:my-3',
  '[&_.chat-finding]:flex [&_.chat-finding]:flex-col [&_.chat-finding]:gap-1.5 [&_.chat-citations]:flex [&_.chat-citations]:flex-wrap',
  '[&_.notice]:rounded-md [&_.notice]:border [&_.notice]:border-border [&_.notice]:bg-muted/40 [&_.notice]:px-2 [&_.notice]:py-1.5',
  '[&_.badge]:w-fit [&_.badge]:rounded [&_.badge]:border [&_.badge]:border-border [&_.badge]:px-1.5 [&_.badge]:text-xs',
  '[&_.suggestion]:w-fit [&_.suggestion]:rounded-md [&_.suggestion]:border [&_.suggestion]:border-border [&_.suggestion]:bg-card',
  '[&_.suggestion]:px-2.5 [&_.suggestion]:py-1 [&_.suggestion]:text-xs [&_.suggestion:hover]:bg-muted [&_.suggestion:disabled]:opacity-50',
  '[&_.secondary]:w-fit [&_.secondary]:rounded-md [&_.secondary]:border [&_.secondary]:border-border [&_.secondary]:bg-card',
  '[&_.secondary]:px-2.5 [&_.secondary]:py-1 [&_.secondary]:text-xs [&_.secondary:hover]:bg-muted [&_.secondary:disabled]:opacity-50',
  '[&_dl_dt]:text-xs [&_dl_dt]:font-semibold [&_dl_dt]:text-muted-foreground [&_dl_dd]:mt-0.5 [&_dl_dd]:mb-2',
  '[&_.error]:text-[hsl(0_91%_71%)] [&_.muted]:text-muted-foreground [&_.dataset-digest]:font-mono',
  '[&_.dataset-digest]:text-xs [&_.dataset-digest]:break-all [&_.dataset-bindings]:grid [&_.dataset-bindings]:gap-1',
].join(' ');

function AnswerText({text, reference}: AnswerMarkdownProps) {
  return <div className="assistant-markdown assistant-markdown-fallback">{reference
    ? text.split(/\[\[([^\]]+)\]\]/g).map((part, index) => <Fragment key={index}>{index % 2 ? reference(part) : part}</Fragment>)
    : text}</div>;
}

const Markdown = lazy(() => import('./AnswerMarkdownContent').then(
  module => ({default: module.AnswerMarkdownContent}),
  () => ({default: AnswerText}),
));

export function AnswerMarkdown(props: AnswerMarkdownProps) {
  return <Suspense fallback={<AnswerText {...props} />}><Markdown {...props} /></Suspense>;
}
