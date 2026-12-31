-- VLC 3 Lua interface. Only the launcher supplies this private directory.
local root = assert(os.getenv("TINYASR_SESSION")) .. "/"
local channel, shown, last_uri, last_draw = nil, "", nil, 0
local sequence = 0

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
    end
    local ms = input and math.max(0, math.floor((vlc.var.get(input, "time") or 0)/1000)) or 0
    local rate = input and vlc.var.get(input, "rate") or 1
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
    vlc.misc.mwait(vlc.misc.mdate() + 50000)
end
