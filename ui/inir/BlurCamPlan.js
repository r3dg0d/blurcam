.pragma library

function parseRegions(text) {
    if (text.length > 2048)
        return { args: [], error: "Rectangle list is too long." }
    if (!text.trim())
        return { args: [], error: "" }
    const rectangles = text.split(";")
    if (rectangles.length > 32)
        return { args: [], error: "Use at most 32 rectangles." }
    const args = []
    for (let i = 0; i < rectangles.length; i++) {
        const fields = rectangles[i].split(",").map(field => field.trim())
        if (fields.length !== 4 || fields.some((field, index) =>
            !/^[0-9]{1,10}$/.test(field) || Number(field) > 2147483647
            || (index >= 2 && Number(field) === 0))) {
            return { args: [], error: "Rectangle " + (i + 1)
                + " needs X,Y,WIDTH,HEIGHT with nonnegative coordinates and positive sizes." }
        }
        args.push("--redact-region", fields.map(field => String(Number(field))).join(","))
    }
    return { args: args, error: "" }
}

function maskedFilePlan(source, destination, rectangles) {
    const regions = parseRegions(rectangles)
    if (regions.error)
        return regions
    if (!regions.args.length)
        return { args: [], error: "Enter at least one fixed rectangle." }
    if (source.length > 4096 || destination.length > 4096
        || !source.startsWith("/") || !destination.startsWith("/")
        || /[\u0000-\u001f\u007f]/.test(source + destination)
        || source === destination || !/\.mkv$/i.test(destination))
        return { args: [], error: "Enter different absolute paths and an .mkv output name." }
    return {
        args: ["file", "--output=" + destination, "--codec", "ffv1",
            "--audio", "drop", "--metadata", "drop", "--privacy-failsafe=true",
            "--failsafe-mode", "full-frame", "--effect", "censor", "--faces", "all",
            "--debug=false", "--overwrite=false", ...regions.args, "--", source],
        error: ""
    }
}
