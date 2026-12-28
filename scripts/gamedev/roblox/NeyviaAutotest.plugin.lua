-- Neyvia autotest: a local Studio plugin with no network access and nothing to approve.
-- It does nothing unless the open place carries ServerStorage/NeyviaAutotest (Neyvia adds that folder only to its own
-- run copies of a place, never to the project's place). Then it starts one play test through StudioTestService with the
-- folder's Args as test arguments, and prints the result as one line. Neyvia reads that line from Studio's own log, so
-- no HTTP permission, port or token is needed. Edit data model only, once per Studio session.
--
-- Warm mode (the folder has a Warm value): after that first test the plugin stays and serves more runs in the same
-- Studio. Neyvia writes each run as a model file into Studio's own content folder (content/neyvia/<Warm>/req-<n>.rbxmx);
-- the plugin reads it with game:GetObjects("rbxasset://..."), swaps in the services it carries (children and simple
-- properties), and plays again. No launch, no place load, no 8 s recovery wait; Neyvia ends this Studio when done.
local RunService = game:GetService("RunService")
if not RunService:IsEdit() then
	return
end
local HttpService = game:GetService("HttpService")
local ServerStorage = game:GetService("ServerStorage")
local hasTests, StudioTestService = pcall(function()
	return game:GetService("StudioTestService")
end)

local function say(id: string, value: any)
	local encoded, line = pcall(function()
		return HttpService:JSONEncode(value)
	end)
	if not encoded then
		line = HttpService:JSONEncode({ succeeded = false, error = "result could not be encoded: " .. tostring(line) })
	end
	print("NEYVIA_AUTOTEST_RESULT " .. id .. " " .. line)
end

-- One play test: quality, BEGIN, ExecutePlayModeAsync, Paul's quality setting back, RESULT.
local function runTest(id: string, argsText: string, quality: string)
	local decoded, args = pcall(function()
		return HttpService:JSONDecode(argsText)
	end)
	if not decoded then
		args = {}
	end
	-- Quality "max" (Level21) or "1".."21": render this run at that level, then put Paul's own setting back.
	-- Every run says the level it renders at, set or not, so a receipt never guesses (8 Dec).
	local restore = {}
	local level = nil
	if quality == "max" then
		level = Enum.QualityLevel.Level21
	elseif tonumber(quality) and tonumber(quality) >= 1 and tonumber(quality) <= 21 then
		level = (Enum.QualityLevel :: any)[string.format("Level%02d", math.floor(tonumber(quality) :: number))]
	end
	local said = {}
	for _, key in { "EditQualityLevel", "QualityLevel" } do
		local ok, err = pcall(function()
			local rendering = settings().Rendering :: any
			if level then
				local was = rendering[key]
				rendering[key] = level
				restore[key] = was
			end
			table.insert(said, key .. "=" .. tostring(rendering[key]))
		end)
		if not ok then
			table.insert(said, key .. " refused: " .. tostring(err))
		end
	end
	print("NEYVIA_AUTOTEST_QUALITY " .. id .. " " .. (level and "set " or "studio ") .. table.concat(said, "; "))
	print("NEYVIA_AUTOTEST_BEGIN " .. id)
	local ok, value = pcall(function()
		return StudioTestService:ExecutePlayModeAsync(args)
	end)
	for key, was in restore do
		pcall(function()
			(settings().Rendering :: any)[key] = was
		end)
	end
	say(id, { succeeded = ok, value = ok and value or nil, error = (not ok) and tostring(value) or nil })
end

-- A property value as Neyvia wrote it: plain JSON for bool/number/string, {Color3={r,g,b}} or {Vector3={x,y,z}}.
local function valueOf(raw: any): any
	if type(raw) ~= "table" then
		return raw
	end
	if raw.Color3 then
		return Color3.new(raw.Color3[1], raw.Color3[2], raw.Color3[3])
	end
	if raw.Vector3 then
		return Vector3.new(raw.Vector3[1], raw.Vector3[2], raw.Vector3[3])
	end
	return nil
end

-- Kept when a service's children are swapped: the engine's own objects, not the place's.
local KEEP = { Terrain = true, Camera = true }
-- Containers the engine creates and will not let go (their Parent cannot change): their contents are swapped instead.
local FIXED = { StarterPlayerScripts = true, StarterCharacterScripts = true }

-- Swap in what a warm request carries. Services/<ClassName> holds Props (a StringValue of JSON properties to set) and,
-- when the service's children changed, Children (every new child: the old ones are destroyed first).
local function swap(request: Instance): { string }
	local notes = {}
	local services = request:FindFirstChild("Services")
	for _, folder in (services and services:GetChildren() or {}) do
		local found, service = pcall(function()
			return game:GetService(folder.Name)
		end)
		if not found or not service then
			table.insert(notes, "no service " .. folder.Name)
			continue
		end
		local props = folder:FindFirstChild("Props")
		if props and props:IsA("StringValue") and props.Value ~= "" then
			local okProps, bag = pcall(function()
				return HttpService:JSONDecode(props.Value)
			end)
			for key, raw in (okProps and bag or {}) do
				local okSet, err = pcall(function()
					(service :: any)[key] = valueOf(raw)
				end)
				if not okSet then
					table.insert(notes, folder.Name .. "." .. key .. ": " .. tostring(err))
				end
			end
		end
		local children = folder:FindFirstChild("Children")
		if children then
			for _, child in service:GetChildren() do
				if not KEEP[child.ClassName] and not FIXED[child.ClassName] then
					pcall(function()
						child:Destroy()
					end)
				end
			end
			for _, child in children:GetChildren() do
				local fixed = FIXED[child.ClassName] and service:FindFirstChildOfClass(child.ClassName)
				if fixed then
					-- a container the engine owns: keep it, swap what is inside
					for _, old in fixed:GetChildren() do
						pcall(function()
							old:Destroy()
						end)
					end
					for _, inner in child:GetChildren() do
						inner.Parent = fixed
					end
				else
					child.Parent = service
				end
			end
		end
	end
	return notes
end

local function serve(token: string)
	local n = 1
	while true do
		local ok, got = pcall(function()
			return game:GetObjects("rbxasset://neyvia/" .. token .. "/req-" .. n .. ".rbxmx")
		end)
		local request = ok and got and got[1]
		if request then
			n += 1
			local runId = request:FindFirstChild("RunId")
			local argsValue = request:FindFirstChild("Args")
			local quality = request:FindFirstChild("Quality")
			local id = runId and runId.Value or ("warm-" .. n)
			local started = os.clock()
			local swapped, notes = pcall(swap, request)
			print("NEYVIA_AUTOTEST_SWAP " .. id .. string.format(" %.2f s ", os.clock() - started)
				.. (swapped and table.concat(notes, "; ") or ("failed: " .. tostring(notes))))
			request:Destroy()
			if swapped then
				runTest(id, argsValue and argsValue.Value or "{}", quality and quality.Value or "")
			else
				say(id, { succeeded = false, error = "warm swap failed: " .. tostring(notes) })
			end
		else
			task.wait(0.2)
		end
	end
end

task.spawn(function()
	local folder
	local deadline = os.clock() + 90
	repeat
		folder = ServerStorage:FindFirstChild("NeyviaAutotest")
		if not folder then
			task.wait(0.5)
		end
	until folder or os.clock() > deadline
	if not folder then
		return
	end
	local runId = folder:FindFirstChild("RunId")
	local argsValue = folder:FindFirstChild("Args")
	if not (runId and runId:IsA("StringValue") and argsValue and argsValue:IsA("StringValue")) then
		return
	end
	local id = runId.Value
	if not hasTests then
		say(id, { succeeded = false, error = "StudioTestService is missing in this Studio" })
		return
	end
	-- Let Studio finish opening the place before the test starts: a play test started while Studio's auto-recovery
	-- check runs (a few seconds after the place opens) is ended by Studio at once, before the game's server exists.
	task.wait(tonumber(folder:GetAttribute("Delay")) or 8)
	local quality = folder:FindFirstChild("Quality")
	runTest(id, argsValue.Value, quality and quality:IsA("StringValue") and quality.Value or "")
	local warm = folder:FindFirstChild("Warm")
	if warm and warm:IsA("StringValue") and warm.Value ~= "" then
		serve(warm.Value)
	end
end)
