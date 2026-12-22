import { memo } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ErrorBoundary } from "./ErrorBoundary";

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
    // A malformed reply must degrade to its raw text, never blank the chat
    // surface. `resetKey` follows the content so the next frame retries.
    <ErrorBoundary resetKey={children} fallback={() => <pre className="markdown-fallback">{children}</pre>}>
      <div className="markdown-body">
        <ReactMarkdown remarkPlugins={REMARK_PLUGINS} components={COMPONENTS}>
          {children}
        </ReactMarkdown>
      </div>
    </ErrorBoundary>
  );
});
