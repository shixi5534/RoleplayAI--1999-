import { memo } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

const REMARK_PLUGINS = [remarkGfm];

const COMPONENTS = {
  a: ({ children: linkChildren, ...props }: React.AnchorHTMLAttributes<HTMLAnchorElement>) => (
    <a {...props} target="_blank" rel="noreferrer noopener">
      {linkChildren}
    </a>
  ),
  table: ({ children: tableChildren }: React.TableHTMLAttributes<HTMLTableElement>) => (
    <div className="markdown-table-wrap">
      <table>{tableChildren}</table>
    </div>
  ),
};

/**
 * Markdown rendering is the most expensive part of a streamed reply. Memoising
 * on `children` means previously rendered messages are skipped whenever a new
 * chunk (or an unrelated UI state such as typing) re-renders the list.
 */
export const Markdown = memo(function Markdown({ children }: { children: string }) {
  return (
    <div className="markdown-body">
      <ReactMarkdown remarkPlugins={REMARK_PLUGINS} components={COMPONENTS}>
        {children}
      </ReactMarkdown>
    </div>
  );
});
