import {renderToStaticMarkup} from "react-dom/server";
import {describe, expect, it, vi} from "vitest";
import type {Config} from "../api/contracts";
import {SignIn} from "./SignIn";

const development: Config = {auth_mode: "development", supabase_url: "", supabase_publishable_key: "", ai_available: false,
  deployment_profile: "local", connection_console_url: null, release_id: null, qa: false};
const supabase: Config = {...development, auth_mode: "supabase", supabase_url: "https://auth.test",
  supabase_publishable_key: "public-test-key"};

describe("the Ontograph sign-in page", () => {
  it("shows the development token form with the Ontograph heading", () => {
    // Given the development config.
    // When the sign-in page renders.
    const html = renderToStaticMarkup(<SignIn config={development} onToken={vi.fn()} />);
    // Then it asks for the development token only, under the Ontograph heading.
    expect(html).toMatch(/<h1[^>]*>Sign in to Ontograph<\/h1>/);
    expect(html).toContain("Development token");
    expect(html).toContain('autoComplete="current-password"');
    expect(html).toContain('type="password"');
    expect(html).not.toContain('type="email"');
    expect(html).toContain("Local development access. Remote connections are blocked.");
    expect(html).toMatch(/<button[^>]*>(?:(?!<\/button>).)*Sign in(?:(?!<\/button>).)*<\/button>/);
    expect(html).toContain("Access follows your Team. A shared link does not grant access.");
    expect(html).not.toContain('role="alert"');
  });

  it("shows the Supabase email and password form", () => {
    // Given the Supabase config.
    // When the sign-in page renders.
    const html = renderToStaticMarkup(<SignIn config={supabase} onToken={vi.fn()} />);
    // Then it asks for the invited account's email and password.
    expect(html).toContain("Email");
    expect(html).toContain('type="email"');
    expect(html).toContain('autoComplete="username"');
    expect(html).toContain("Password");
    expect(html).toContain('autoComplete="current-password"');
    expect(html).not.toContain("Development token");
    expect(html).toContain("Sign in with your invited account.");
  });

  it("shows a passed error as an alert", () => {
    // Given a sign-in that the server refused.
    // When the page renders with that sentence.
    const html = renderToStaticMarkup(<SignIn config={development} onToken={vi.fn()} error="Invalid development token" />);
    // Then the sentence is an alert.
    expect(html).toMatch(/<p[^>]*role="alert"[^>]*>Invalid development token<\/p>/);
  });
});
