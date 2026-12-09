import { describe, expect, it, vi } from "vitest";
import { captureInvitation, passwordProblem } from "./invitation";

const link = "https://casefile.test/#access_token=synthetic-access&refresh_token=synthetic-refresh&type=invite";
function capture(href: string) {
  const replace = vi.fn();
  const result = captureInvitation({ href, replace });
  return { result, replace };
}

describe("invitation callback boundary", () => {
  it.each(["invite", "recovery"])("captures %s and scrubs before returning credentials", type => {
    const { result, replace } = capture(link.replace("type=invite", `type=${type}`));
    expect(replace).toHaveBeenCalledExactlyOnceWith("/");
    expect(result).toEqual({ kind: "valid", credentials: {
      access_token: "synthetic-access", refresh_token: "synthetic-refresh", type,
    } });
  });
  it.each([
    link.replace("invite", "signup"), link.replace("&refresh_token=synthetic-refresh", ""),
    `${link}&type=invite`, `${link}&access_token=other`, `${link}&error_description=secret`,
    link.replace("synthetic-access", "a".repeat(8193)), link.replace("/#", "/elsewhere#"),
    link.replace("/#", "/?"), `${link}&expires_in=0`,
    "https://casefile.test/?error=access_denied&error_description=secret",
  ])("rejects invalid callbacks without retaining secrets", href => {
    const { result, replace } = capture(href);
    expect(result).toEqual({ kind: "invalid" });
    expect(replace).toHaveBeenCalledOnce();
    expect(JSON.stringify(replace.mock.calls)).not.toMatch(/secret|synthetic-access|synthetic-refresh/);
  });
  it("preserves ordinary query and anchor navigation", () => {
    const { result, replace } = capture("https://casefile.test/?view=graph#evidence");
    expect(result).toEqual({ kind: "none" });
    expect(replace).not.toHaveBeenCalled();
  });
  it("keeps a type query that carries no credential, such as an entities deep link", () => {
    // Given a signed-out deep link whose only query key is the explorer's type tab
    // When the invitation boundary reads it
    const { result, replace } = capture("https://ontograph.test/entities?type=person&sort=nationality");
    // Then it is ordinary navigation and the URL is left alone
    expect(result).toEqual({ kind: "none" });
    expect(replace).not.toHaveBeenCalled();
  });
  it("still scrubs a type query that arrives beside fragment credentials", () => {
    // Given an invitation link whose query adds a type key beside the fragment credentials
    // When the invitation boundary reads it
    const { result, replace } = capture(link.replace("/#", "/?type=invite#"));
    // Then the link is rejected and the whole URL is scrubbed
    expect(result).toEqual({ kind: "invalid" });
    expect(replace).toHaveBeenCalledExactlyOnceWith("/");
  });
  it("scrubs sensitive query parameters alongside a valid fragment", () => {
    const { result, replace } = capture(link.replace("/#", "/?code=secret&view=graph#"));
    expect(result).toEqual({ kind: "invalid" });
    expect(replace).toHaveBeenCalledExactlyOnceWith("/?view=graph");
  });
});

describe("new password boundary", () => {
  it.each(["", "short", "a".repeat(129)])("bounds passwords", password => {
    expect(passwordProblem(password, password)).not.toBe("");
  });
  it("requires confirmation", () => {
    expect(passwordProblem("synthetic-password", "different-password")).not.toBe("");
  });
  it.each([12, 128])("accepts matching passwords at length %i", length => {
    expect(passwordProblem("a".repeat(length), "a".repeat(length))).toBe("");
  });
});
