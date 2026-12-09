import {describe, expect, it} from "vitest";
import {revisionDecisionSchema, revisionSchema} from "./datasetContracts";
import {pipelineRevisionFixture, qualityReportFixture} from "./dataFixtures";
import {blocksApproval, qualityCheckSchema, qualityPolicySchema, qualityReportSchema, requiredWarningIds} from "./qualityContracts";

const REQUEST_ID = "00000000-0000-4000-8000-000000000001";

function withBlocking(status: "passed" | "failed" | "not_evaluable") {
  return qualityReportSchema.parse({...qualityReportFixture, results: qualityReportFixture.results
    .map(result => result.severity === "blocking" ? {...result, status} : result)});
}

describe("quality contracts", () => {
  it("requires every failed or unevaluable warning to be acknowledged", () => {
    // Given a report with a passed blocking check, a failed warning and an unevaluable warning.
    // Then both warnings need an acknowledgement, in order.
    expect(requiredWarningIds(qualityReportFixture)).toEqual(["warn-1", "warn-2"]);
    expect(requiredWarningIds(null)).toEqual([]);
  });

  it("blocks approval on a failed or unevaluable blocking check", () => {
    // Given the report with its blocking check passed, failed or not evaluable.
    // Then only a blocking check that did not pass blocks approval.
    expect(blocksApproval(qualityReportFixture)).toBe(false);
    expect(blocksApproval(withBlocking("failed"))).toBe(true);
    expect(blocksApproval(withBlocking("not_evaluable"))).toBe(true);
    expect(blocksApproval(null)).toBe(false);
  });

  it("parses typed allowed values and the exact quality decision binding", () => {
    // Given a policy check and an approval request for a revision with a quality report.
    const revision = revisionSchema.parse({...pipelineRevisionFixture, quality_policy_version: 2,
      quality_report: qualityReportFixture});
    // When they cross their contracts.
    const check = qualityCheckSchema.parse({kind: "allowed_values", id: "a", name: "Accepted", severity: "blocking",
      property_name: "flag", values: [true, 0, null, "open"]});
    const decision = revisionDecisionSchema.parse({...revision, acknowledged: true,
      quality_report_digest: qualityReportFixture.digest, acknowledged_warning_ids: ["warn-1", "warn-2"]});
    // Then scalar types and the warning and report binding survive.
    expect(check).toHaveProperty("values", [true, 0, null, "open"]);
    expect(decision).toMatchObject({quality_policy_version: 2, quality_report_digest: qualityReportFixture.digest,
      acknowledged_warning_ids: ["warn-1", "warn-2"]});
  });

  it("parses policy versions without a scope id", () => {
    // Given a policy version as the server sends it.
    const policy = {dataset_id: "d1", version: 1, name: "Required names", request_id: REQUEST_ID, created_by: "ana",
      created_at: "now", checks: [{kind: "required", id: "c1", name: "Names", severity: "blocking", property_name: "name"}]};
    // When it crosses the policy contract.
    // Then it parses unchanged.
    expect(qualityPolicySchema.parse(policy)).toEqual(policy);
  });
});
