import {Children, Fragment, createContext, useContext, type ReactNode} from 'react';
import Markdown, {type Components} from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type {AnswerMarkdownProps} from './AnswerMarkdown';

const ReferenceContext = createContext<AnswerMarkdownProps['reference']>(undefined);

function Cited({children}: {readonly children?: ReactNode}) {
  const reference = useContext(ReferenceContext);
  return Children.map(children, child => typeof child !== 'string' || !reference ? child
    : child.split(/\[\[([^\]]+)\]\]/g).map((part, index) => <Fragment key={index}>{index % 2 ? reference(part) : part}</Fragment>));
}

// Built once: new component types on every render would remount each paragraph and its citation buttons.
const components: Components = {
  p: ({children}) => <p><Cited>{children}</Cited></p>,
  h1: ({children}) => <h1><Cited>{children}</Cited></h1>, h2: ({children}) => <h2><Cited>{children}</Cited></h2>,
  h3: ({children}) => <h3><Cited>{children}</Cited></h3>, h4: ({children}) => <h4><Cited>{children}</Cited></h4>,
  h5: ({children}) => <h5><Cited>{children}</Cited></h5>, h6: ({children}) => <h6><Cited>{children}</Cited></h6>,
  li: ({children}) => <li><Cited>{children}</Cited></li>, strong: ({children}) => <strong><Cited>{children}</Cited></strong>,
  em: ({children}) => <em><Cited>{children}</Cited></em>, del: ({children}) => <del><Cited>{children}</Cited></del>,
  th: ({children}) => <th><Cited>{children}</Cited></th>, td: ({children}) => <td><Cited>{children}</Cited></td>,
  table: ({children}) => <div className="assistant-table-scroll"><table>{children}</table></div>,
  a: ({href, children, ...props}) => 'data-footnote-ref' in props ? <span className="assistant-model-note">note {children}</span>
    : href && /^(https?:|mailto:)/i.test(href)
    ? <a className="assistant-external-link" href={href} target="_blank" rel="noopener noreferrer">{children}<span aria-label="External link"> ↗</span></a>
    : <span>{children}</span>,
  section: ({children, ...props}) => <section className={'data-footnotes' in props ? 'assistant-model-notes' : undefined}>{children}</section>,
  img: ({alt}) => <span>{alt ? `[Image: ${alt}]` : '[Image omitted]'}</span>,
};
const remarkPlugins = [remarkGfm];
const remarkRehypeOptions = {footnoteLabel: 'Model notes (not citations)', footnoteLabelTagName: 'h4'};

export function AnswerMarkdownContent({text, reference}: AnswerMarkdownProps) {
  return <div className="assistant-markdown"><ReferenceContext value={reference}><Markdown skipHtml remarkPlugins={remarkPlugins}
    remarkRehypeOptions={remarkRehypeOptions} components={components}>{text}</Markdown></ReferenceContext></div>;
}
