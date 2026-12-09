import {renderToStaticMarkup} from "react-dom/server";
import {describe, expect, it} from "vitest";
import {DataTableColumnHeader} from "./data-table-column-header";
import {DataTablePagination} from "./data-table-pagination";

const text = (markup: string) => markup.replaceAll("<!-- -->", "");
const buttonTag = (markup: string, label: string) =>
  new RegExp(`<button[^>]*aria-label="${label}"[^>]*>`).exec(markup)?.[0] ?? "";

describe("data table primitives", () => {
  it("marks the active sort direction and leaves other headers unsorted", () => {
    // Given the Nationality header.
    const header = (currentSortBy: string | null, currentSortOrder: "asc" | "desc") => renderToStaticMarkup(
      <DataTableColumnHeader title="Nationality" sortKey="nationality" currentSortBy={currentSortBy}
        currentSortOrder={currentSortOrder} onSort={() => {}} />);
    // When it is rendered under each current sort.
    // Then the icon shows the active direction only for its own key.
    expect(header("nationality", "asc")).toContain('data-testid="sort-icon-asc"');
    expect(header("nationality", "desc")).toContain('data-testid="sort-icon-desc"');
    expect(header("name", "desc")).toContain('data-testid="sort-icon-none"');
    expect(header(null, "asc")).toContain('data-testid="sort-icon-none"');
    expect(header("nationality", "desc")).not.toContain("sort-icon-asc");
    // And the title is inside a button.
    expect(header(null, "asc")).toMatch(/<button[^>]*>[^]*Nationality[^]*<\/button>/);
  });

  it("shows the page count and disables the ends", () => {
    // Given page 1 of 2 and page 2 of 2.
    const first = renderToStaticMarkup(<DataTablePagination page={1} totalPages={2} onPageChange={() => {}} />);
    const last = renderToStaticMarkup(<DataTablePagination page={2} totalPages={2} onPageChange={() => {}} />);
    // Then the count reads as text and only the end that cannot move is disabled.
    expect(text(first)).toContain("Page 1 of 2");
    expect(buttonTag(first, "Previous Page")).toMatch(/\sdisabled=""/);
    expect(buttonTag(first, "Next Page")).not.toMatch(/\sdisabled=""/);
    expect(buttonTag(first, "Next Page")).not.toBe("");
    expect(text(last)).toContain("Page 2 of 2");
    expect(buttonTag(last, "Next Page")).toMatch(/\sdisabled=""/);
    expect(buttonTag(last, "Previous Page")).not.toMatch(/\sdisabled=""/);
  });
});
