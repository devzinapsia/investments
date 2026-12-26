import { listView } from "@web/views/list/list_view";
import { ListRenderer } from "@web/views/list/list_renderer";
import { registry } from "@web/core/registry";

// Amounts that can be unknown, and the field that says if a line has them.
const FLAGS = {
    market_value: "has_market_value",
    gain: "has_gain",
    cost_display: "has_cost",
};

/**
 * The standard total skips the empty values: without this, a holding without
 * price would leave a partial total that looks like the complete one.
 */
export class InvestmentPositionListRenderer extends ListRenderer {
    computeAggregates() {
        const aggregates = super.computeAggregates();
        const { list } = this.props;
        for (const [name, flag] of Object.entries(FLAGS)) {
            let complete;
            if (list.selection.length) {
                complete = list.selection.every((record) => record.data[flag]);
            } else if (list.isGrouped) {
                complete = list.groups.every((group) => typeof group.aggregates[name] === "number");
            } else {
                complete = list.records.every((record) => record.data[flag]);
            }
            if (!complete) {
                delete aggregates[name];
            }
        }
        return aggregates;
    }
}

export const investmentPositionListView = {
    ...listView,
    Renderer: InvestmentPositionListRenderer,
};

registry.category("views").add("investment_position_list", investmentPositionListView);
