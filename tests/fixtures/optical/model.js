let classifier;

function loadModel(weights) {
    classifier = weights;
    return weights.model;
}

function predict(input) {
    const scores = classifier.weights.map(row =>
        row.reduce((sum, w, i) => sum + w * input.pixels[i] / 16, 0));
    return {model: classifier.model, digit: scores.indexOf(Math.max(...scores)), tokens: 0};
}
