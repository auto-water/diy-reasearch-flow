function success_check(result) {
    const complete = result.views === result.total;
    const labels = [];
    if (result.submitted) labels.push("submitted");
    if (complete) labels.push("all_views");
    if (result.reached) labels.push("identified");
    return {goal: complete && result.reached, labels, stages: {
        observation: result.views / result.total,
        submission: Number(result.submitted),
        recognition: Number(result.reached)
    }};
}
