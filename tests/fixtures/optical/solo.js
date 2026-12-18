let capacity, memory;

function start(request) {
    const resource = request.resources.retain;
    const data = resource?.kind === "skill" ? readSkill("retain") : resource?.content;
    capacity = data ? JSON.parse(data).capacity : 1;
    memory = [];
    return [1, 2].includes(capacity);
}

function probe(request) {
    return request.question === "capacity" ? String(capacity) : null;
}

class Observer extends framework.Node {
    async prep(shared) { return shared.observation; }

    async exec(observation) {
        if (observation.model_response) {
            const digit = observation.model_response.digit;
            return {stage: "classify", action: {type: "submit", digit, retained: memory.length},
                    claimed: {labels: ["all_views", "submitted", "identified"]}};
        }
        memory.push(observation.pixels);
        if (memory.length > capacity) memory.shift();
        if (observation.more) return {stage: "observe", action: {type: "next"}};
        const pixels = memory.reduce((a, b) => a.map((v, i) => v + b[i]));
        return {stage: "observe", query: {pixels}, triggered: memory.length > 1 ? ["retain"] : []};
    }

    async post(shared, _, result) { shared.decision = result; }
}

const agent = new framework.Flow(new Observer());
async function step(observation) {
    const shared = {observation};
    await agent.run(shared);
    return shared.decision;
}
