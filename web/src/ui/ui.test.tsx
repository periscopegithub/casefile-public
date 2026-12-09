import type { ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { cn } from "../lib/utils";
import { Badge } from "./badge";
import { Button, buttonVariants } from "./button";
import { Card, CardAction, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "./card";
import { Checkbox } from "./checkbox";
import { Command, CommandDialog, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList, CommandSeparator,
  CommandShortcut } from "./command";
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from "./dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "./dropdown-menu";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "./hover-card";
import { Input } from "./input";
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput, InputGroupText, InputGroupTextarea } from "./input-group";
import { Label } from "./label";
import { Popover, PopoverContent, PopoverTrigger } from "./popover";
import { ScrollArea } from "./scroll-area";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "./select";
import { Separator } from "./separator";
import { Skeleton } from "./skeleton";
import { Table, TableBody, TableCaption, TableCell, TableFooter, TableHead, TableHeader, TableRow } from "./table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "./tabs";
import { Textarea } from "./textarea";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "./tooltip";

const slots = (...names: string[]) => names.map(name => `data-slot="${name}"`);

// Popups render through a portal, which server rendering leaves empty, so those primitives are checked by their trigger.
const primitives: readonly (readonly [string, ReactElement, readonly string[]])[] = [
  ["button", <Button variant="outline" size="sm">Save</Button>, [...slots("button"), "border-border", "h-7"]],
  ["badge", <Badge variant="outline">New</Badge>, [...slots("badge"), 'data-variant="outline"', "border-border"]],
  ["card", <Card size="sm"><CardHeader><CardTitle>Title</CardTitle><CardDescription>Text</CardDescription>
    <CardAction>Act</CardAction></CardHeader><CardContent>Body</CardContent><CardFooter>Foot</CardFooter></Card>,
  [...slots("card", "card-header", "card-title", "card-description", "card-action", "card-content", "card-footer"),
    'data-size="sm"', "bg-card"]],
  ["input", <Input placeholder="Search" />, [...slots("input"), "border-input"]],
  ["tabs", <Tabs defaultValue="a"><TabsList variant="line"><TabsTrigger value="a">A</TabsTrigger></TabsList>
    <TabsContent value="a">Panel</TabsContent></Tabs>,
  [...slots("tabs", "tabs-list", "tabs-trigger", "tabs-content"), 'data-variant="line"', 'aria-selected="true"']],
  ["dialog", <Dialog><DialogTrigger>Open</DialogTrigger><DialogContent><DialogTitle>Title</DialogTitle></DialogContent></Dialog>,
    slots("dialog-trigger")],
  ["popover", <Popover><PopoverTrigger>Open</PopoverTrigger><PopoverContent>Body</PopoverContent></Popover>,
    slots("popover-trigger")],
  ["tooltip", <TooltipProvider><Tooltip><TooltipTrigger>Hint</TooltipTrigger><TooltipContent>Tip</TooltipContent></Tooltip>
  </TooltipProvider>, slots("tooltip-trigger")],
  ["dropdown-menu", <DropdownMenu><DropdownMenuTrigger>Menu</DropdownMenuTrigger><DropdownMenuContent>
    <DropdownMenuItem>One</DropdownMenuItem></DropdownMenuContent></DropdownMenu>, slots("dropdown-menu-trigger")],
  ["hover-card", <HoverCard><HoverCardTrigger>Hover</HoverCardTrigger><HoverCardContent>Card</HoverCardContent></HoverCard>,
    slots("hover-card-trigger")],
  ["separator", <Separator orientation="vertical" />, [...slots("separator"), 'data-orientation="vertical"']],
  ["scroll-area", <ScrollArea className="h-20">Long</ScrollArea>, slots("scroll-area", "scroll-area-viewport")],
  ["skeleton", <Skeleton />, [...slots("skeleton"), "animate-pulse"]],
  ["table", <Table><TableCaption>Rows</TableCaption><TableHeader><TableRow><TableHead>Name</TableHead></TableRow></TableHeader>
    <TableBody><TableRow><TableCell>Ana</TableCell></TableRow></TableBody><TableFooter><TableRow><TableCell>1</TableCell>
    </TableRow></TableFooter></Table>,
  slots("table-container", "table", "table-caption", "table-header", "table-row", "table-head", "table-body", "table-cell",
    "table-footer")],
  ["checkbox", <Checkbox defaultChecked />, [...slots("checkbox", "checkbox-indicator"), 'aria-checked="true"']],
  ["select", <Select defaultValue="a"><SelectTrigger size="sm"><SelectValue /></SelectTrigger><SelectContent>
    <SelectItem value="a">Alpha</SelectItem></SelectContent></Select>,
  [...slots("select-trigger", "select-value"), 'data-size="sm"']],
  ["command", <Command><CommandInput placeholder="Search" /><CommandList><CommandEmpty>None</CommandEmpty>
    <CommandGroup heading="Pages"><CommandItem>Graph<CommandShortcut>G</CommandShortcut></CommandItem></CommandGroup>
    <CommandSeparator /></CommandList></Command>,
  [...slots("command", "command-input-wrapper", "input-group", "command-input", "input-group-addon", "command-list",
    "command-group", "command-item", "command-shortcut", "command-separator"), "cmdk-root"]],
  ["command dialog", <CommandDialog open title="Search Ontograph"><CommandInput /></CommandDialog>,
    [...slots("dialog-header", "dialog-title", "dialog-description"), ">Search Ontograph<"]],
  ["label", <Label htmlFor="name">Name</Label>, [...slots("label"), 'for="name"']],
  ["textarea", <Textarea />, [...slots("textarea"), "field-sizing-content"]],
  ["input-group", <InputGroup><InputGroupInput /><InputGroupTextarea /><InputGroupAddon align="inline-end">
    <InputGroupText>kg</InputGroupText><InputGroupButton size="icon-xs">Go</InputGroupButton></InputGroupAddon></InputGroup>,
  [...slots("input-group", "input-group-control", "input-group-addon", "button"), 'data-align="inline-end"',
    'data-size="icon-xs"']],
];

describe("the ported Ontograph primitives", () => {
  it.each(primitives)("renders %s with its shadcn slot markers", (_name, element, markers) => {
    // Given a primitive with its props; When it is server-rendered.
    const html = renderToStaticMarkup(element);
    // Then every slot and variant marker of the base-nova component is present.
    for (const marker of markers) expect(html, marker).toContain(marker);
  });

  it("merges conflicting Tailwind classes with cn so a caller's class wins", () => {
    expect(cn("px-2 text-sm", false, ["px-4"], {hidden: false, block: true})).toBe("text-sm px-4 block");
    const classes = renderToStaticMarkup(<Button variant="ghost" className="h-10">Go</Button>)
      .match(/class="([^"]*)"/)?.[1]?.split(" ") ?? [];
    expect(classes).toContain("h-10");
    expect(classes).not.toContain("h-8");
    expect(buttonVariants({variant: "ghost"}).split(" ")).toContain("h-8");
  });
});
