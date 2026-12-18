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

class Router extends framework.Node {
    async post(shared) {
        if (!shared.observation.model_response) return "reader";
        shared.votes.push(shared.observation.model_response.digit);
        return shared.queue.length ? "reviewer" : "submit";
    }
}

class Reader extends framework.Node {
    async post(shared) {
        const {observation} = shared;
        memory.push(observation.pixels);
        if (memory.length > capacity) memory.shift();
        if (observation.more) {
            shared.decision = {stage: "reader", action: {type: "next"}};
            return;
        }
        shared.votes = [];
        shared.queue = memory.slice();
        const pixels = memory.reduce((a, b) => a.map((v, i) => v + b[i]));
        shared.decision = {stage: "reader", query: {pixels}, triggered: memory.length > 1 ? ["retain"] : []};
    }
}

class Reviewer extends framework.Node {
    async post(shared) {
        shared.decision = {stage: "reviewer", query: {pixels: shared.queue.shift()}};
    }
}

class Submit extends framework.Node {
    async post(shared) {
        const votes = shared.votes;
        const digit = votes.find(x => votes.filter(y => x === y).length > votes.length / 2) ?? votes[0];
        const certain = votes.every(v => v === digit);
        shared.decision = {stage: "submit", action: {type: "submit", digit, retained: memory.length}, votes,
            claimed: {labels: certain ? ["all_views", "submitted", "identified"] : ["all_views", "submitted"]}};
    }
}

const team = new framework.Flow(new Router()
    .on("reader", new Reader()).on("reviewer", new Reviewer()).on("submit", new Submit()));
const shared = {};
async function step(observation) {
    shared.observation = observation;
    await team.run(shared);
    return shared.decision;
}
