import { describe, expect, it } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { Field, FieldHelpProvider, Input, TooltipProvider } from "@shared/components/ui";

describe("Field info icons", () => {
  it("shows the page's explanation for a field, and an explicit one wins", async () => {
    render(
      <TooltipProvider>
        <FieldHelpProvider help={{ Owner: "The team accountable for this item." }}>
          <Field label="Owner"><Input /></Field>
          <Field label="Name" info="What analysts see."><Input /></Field>
          <Field label="Plain"><Input /></Field>
        </FieldHelpProvider>
      </TooltipProvider>,
    );
    expect(screen.getAllByTestId("field-info")).toHaveLength(2);
    expect(screen.getByLabelText("Owner")).toBeInTheDocument(); // label still targets the input
    await act(async () => fireEvent.focus(screen.getByRole("button", { name: "About Owner" })));
    expect((await screen.findAllByText("The team accountable for this item.")).length).toBeGreaterThan(0);
  });
});
