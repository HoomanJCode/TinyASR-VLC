-- VLC 3 Lua interface. Only the launcher supplies this private directory.
local root = assert(os.getenv("TINYASR_SESSION")) .. "/"
local channel, shown, last_uri, last_draw = nil, "", nil, 0
local sequence = 0
local sample, sampled_at, previous_state, previous_rate


local function clear()
    if channel and shown ~= "" then pcall(vlc.osd.channel_clear, channel) end
    shown = ""
end

local function draw(text)
    local now = vlc.misc.mdate()
    if text == shown and (text == "" or now - last_draw < 220000) then return end
    clear()
    if text == "" then return end
    if not channel then
        local ok, id = pcall(vlc.osd.channel_register)
        if not ok then return end -- vout may still be starting
        channel = id
    end
    vlc.osd.message(text, channel, "bottom", 400000)
    shown, last_draw = text, now
end

local function current(ms)
    local file = io.open(root .. "cues", "rb")
    if not file then return "" end
    local text = ""
    if file:read("*l") == tostring(sequence) then
        for line in file:lines() do
            local a, b, body = line:match("^(%d+)\t(%d+)\t(.+)$")
            if a and tonumber(a) <= ms and ms < tonumber(b) then
                text = body:gsub("\031", "\n")
                break
            end
        end
    end
    file:close()
    return text
end

local function tick()
    local input = vlc.object.input()
    local item = input and vlc.input.item()
    local state = vlc.playlist.status()
    local uri = item and item:uri() or ""
    if not uri:match("^file:///") or uri:find("[\r\n]") or
       (state ~= "playing" and state ~= "paused") then uri = "" end
    if uri ~= last_uri then
        clear()
        sequence, last_uri, channel = sequence + 1, uri, nil
        sample = nil
    end
    local ms = input and math.max(0, math.floor((vlc.var.get(input, "time") or 0)/1000)) or 0
    local rate = input and vlc.var.get(input, "rate") or 1
    -- VLC 3 may refresh input time only every few hundred milliseconds.
    -- Interpolate briefly between samples and always re-anchor on changes.
    local wall = vlc.misc.mdate()
    if sample ~= ms or previous_state ~= state or previous_rate ~= rate then
        sample, sampled_at, previous_state, previous_rate = ms, wall, state, rate
    elseif state == "playing" and ms > 0 then
        ms = ms + math.floor(math.min(250000, wall - sampled_at) * rate / 1000)
    end
    local file = assert(io.open(root .. "next", "wb"))
    file:write(sequence, "\n", ms, "\n", rate, "\n", state, "\n", uri, "\n")
    file:close()
    assert(os.rename(root .. "next", root .. "clock"))
    draw(uri ~= "" and current(ms) or "")
end

while true do
    local ok, err = pcall(tick)
    if not ok then
        clear()
        vlc.msg.err("TinyASR: " .. tostring(err))
    end
    if not pcall(vlc.misc.mwait, vlc.misc.mdate() + 50000) then break end
end
