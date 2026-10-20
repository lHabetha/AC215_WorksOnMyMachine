-- osm2pgsql (2.x) flex style for the Earthgrep Geo VM: every tagged OSM object with ALL its tags (jsonb), WGS84.
--   osm2pgsql -O flex -S infra/geo/earthgrep-osm.lua ...      (infra/geo/import.sh; design in docs/ms2/geo.md)
--
-- Tables (osm_type is 'N', 'W' or 'R'; earthgrep_tools turns it into "node/123", "way/123", "relation/123"):
--   osm_polygons  closed ways that are areas + multipolygon and boundary relations; MultiPolygon, area_m2
--   osm_points    every tagged node (wind turbines, towers, peaks, ... are usually nodes); Point
--   osm_lines     every other tagged way (runways, dams, power lines, roads, rivers, ...); LineString
-- Other relation types (routes, sites, ...) are not stored. Untagged objects never are (they only give geometry).

local srid = 4326
local ids = { type = 'any', type_column = 'osm_type', id_column = 'osm_id' }

local polygons = osm2pgsql.define_table({
    name = 'osm_polygons',
    ids = ids,
    columns = {
        { column = 'name', type = 'text' },
        { column = 'tags', type = 'jsonb', not_null = true },
        { column = 'geom', type = 'multipolygon', projection = srid, not_null = true },
        -- on the WGS84 spheroid, of the full-resolution outline
        { column = 'area_m2', type = 'real', sql_type = 'double precision' },
    },
    indexes = { { column = 'geom', method = 'gist' } },
})

local points = osm2pgsql.define_table({
    name = 'osm_points',
    ids = ids,
    columns = {
        { column = 'name', type = 'text' },
        { column = 'tags', type = 'jsonb', not_null = true },
        { column = 'geom', type = 'point', projection = srid, not_null = true },
    },
    indexes = { { column = 'geom', method = 'gist' } },
})

local lines = osm2pgsql.define_table({
    name = 'osm_lines',
    ids = ids,
    columns = {
        { column = 'name', type = 'text' },
        { column = 'tags', type = 'jsonb', not_null = true },
        { column = 'geom', type = 'linestring', projection = srid, not_null = true },
    },
    indexes = { { column = 'geom', method = 'gist' } },
})

-- A closed way is an area unless area=no or its tags describe something linear (a roundabout, a fence around a
-- field, a city wall, a coastline ring). area=yes always wins.
local linear_values = {
    natural = { coastline = true, cliff = true, ridge = true, arete = true, tree_row = true, earth_bank = true },
    man_made = { embankment = true, pipeline = true, breakwater = true, groyne = true, dyke = true, cutline = true },
    power = { line = true, minor_line = true, cable = true },
    aeroway = { runway = true, taxiway = true, taxilane = true },
    leisure = { track = true, slipway = true },
}
local area_waterways = { riverbank = true, dock = true, boatyard = true, dam = true }

local function closed_way_is_area(tags)
    if tags.area == 'yes' then
        return true
    end
    if tags.area == 'no' then
        return false
    end
    if tags.highway or tags.barrier or tags.railway or tags.route or tags.historic == 'citywalls' then
        return false
    end
    if tags.waterway and not area_waterways[tags.waterway] then
        return false
    end
    for key, values in pairs(linear_values) do
        if tags[key] and values[tags[key]] then
            return false
        end
    end
    return true
end

local function insert_area(object, geom)
    if geom:is_null() then
        return
    end
    polygons:insert({
        name = object.tags.name,
        tags = object.tags,
        geom = geom,
        area_m2 = geom:spherical_area(),
    })
end

function osm2pgsql.process_node(object)
    points:insert({ name = object.tags.name, tags = object.tags, geom = object:as_point() })
end

function osm2pgsql.process_way(object)
    if object.is_closed and #object.nodes >= 4 and closed_way_is_area(object.tags) then
        insert_area(object, object:as_polygon())
    else
        local geom = object:as_linestring()
        if not geom:is_null() then
            lines:insert({ name = object.tags.name, tags = object.tags, geom = geom })
        end
    end
end

local function has_tags_besides_type(tags)
    for k, _ in pairs(tags) do
        if k ~= 'type' then
            return true
        end
    end
    return false
end

function osm2pgsql.process_relation(object)
    local t = object.tags.type
    -- a relation tagged only type=multipolygon describes nothing on its own (its member ways carry the tags)
    if (t == 'multipolygon' or t == 'boundary') and has_tags_besides_type(object.tags) then
        insert_area(object, object:as_multipolygon())
    end
end
