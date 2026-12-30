import "@testing-library/jest-dom/vitest";

// jsdom's stylesheet hides [popover] but it has no Popover API: show / hide it so role queries see what a user sees.
HTMLElement.prototype.showPopover = function () { this.style.display = "flex"; };
HTMLElement.prototype.hidePopover = function () { this.style.display = "none"; };
