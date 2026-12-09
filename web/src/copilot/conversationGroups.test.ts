import {describe, expect, it} from "vitest";
import {DATE_GROUPS, dateGroup, groupConversations} from "./conversationGroups";

const now = new Date(2026, 10, 25, 12, 0);
const at = (day: number, hour: number, minute = 0, month = 10) => new Date(2026, month, day, hour, minute).toISOString();
const conversation = (id: string, updatedAt: string) =>
  ({id, title: `Conversation ${id}`, created_at: updatedAt, updated_at: updatedAt});

describe("the conversation date groups", () => {
  it("groups conversations by their last update into Today, Yesterday, This week, This month and Older", () => {
    // Given conversations updated this morning, late yesterday, 3, 20 and 60 days ago.
    const rows = [
      conversation("today", at(25, 9)),
      conversation("yesterday", at(24, 23, 30)),
      conversation("week", at(22, 12)),
      conversation("month", at(5, 12)),
      conversation("older", at(26, 12, 0, 8)),
    ];
    // When they are grouped.
    const groups = groupConversations(rows, now);
    // Then each falls in its own group, in the overlay's order.
    expect([...DATE_GROUPS]).toEqual(["Today", "Yesterday", "This week", "This month", "Older"]);
    expect(groups.map(group => group.group)).toEqual([...DATE_GROUPS]);
    expect(groups.map(group => group.rows.map(row => row.id))).toEqual([["today"], ["yesterday"], ["week"], ["month"], ["older"]]);
    // And the day boundaries are local calendar days.
    expect(dateGroup(at(25, 0, 0), now)).toBe("Today");
    expect(dateGroup(at(24, 0, 0), now)).toBe("Yesterday");
    expect(dateGroup(at(23, 23, 59), now)).toBe("This week");
    expect(dateGroup(at(19, 0, 0), now)).toBe("This week");
    expect(dateGroup(at(18, 23, 59), now)).toBe("This month");
    expect(dateGroup(at(27, 0, 0, 9), now)).toBe("This month");
    expect(dateGroup(at(26, 23, 59, 9), now)).toBe("Older");
    expect(dateGroup(at(26, 9), now)).toBe("Today");
  });

  it("keeps the server order inside a group and leaves out empty groups", () => {
    // Given conversations in the server's order, none of them from yesterday, this week or this month.
    const rows = [
      conversation("b", at(25, 11)),
      conversation("old", at(1, 12, 0, 0)),
      conversation("a", at(25, 8)),
      conversation("older", at(2, 12, 0, 0)),
    ];
    // When they are grouped.
    const groups = groupConversations(rows, now);
    // Then only Today and Older are listed, each in the server's order.
    expect(groups).toEqual([
      {group: "Today", rows: [rows[0], rows[2]]},
      {group: "Older", rows: [rows[1], rows[3]]},
    ]);
    // And search results group by their conversation's last update the same way.
    const results = rows.map(row => ({conversation: row, snippet: row.title, matched_field: "title" as const,
      turn_id: null, status: null}));
    expect(groupConversations(results, now).map(group => [group.group, group.rows.map(row => row.conversation.id)]))
      .toEqual([["Today", ["b", "a"]], ["Older", ["old", "older"]]]);
    // And no rows give no groups.
    expect(groupConversations([], now)).toEqual([]);
  });

  it("puts a conversation with an unreadable date under Older", () => {
    // Given a conversation whose last update cannot be read.
    const rows = [conversation("broken", "not a date"), conversation("today", at(25, 10))];
    // When it is grouped.
    // Then it is listed under Older.
    expect(dateGroup("not a date", now)).toBe("Older");
    expect(groupConversations(rows, now).map(group => [group.group, group.rows.map(row => row.id)]))
      .toEqual([["Today", ["today"]], ["Older", ["broken"]]]);
  });
});
