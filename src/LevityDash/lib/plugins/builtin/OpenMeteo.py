import asyncio
import json
from datetime import datetime, timedelta

from LevityDash.lib.config import userConfig
from LevityDash.lib.plugins.schema import SchemaSpecialKeys as tsk
from LevityDash.lib.plugins.utils import ScheduledEvent
from LevityDash.lib.plugins.web import Endpoint, REST, URLs
from LevityDash.lib.plugins.web.errors import APIError

#: The zone the forecast request names. Open-Meteo writes its ISO times in that zone with no
#: offset, so they have to be read in it and not in the machine's.
userConfig.loc  # fills in [Location], timezone included, when the config lacks it
_requestZone = userConfig.tz


def _zoneKwargs() -> dict:
	# A fresh dict per entry: the schema resolves `tz` in place.
	return {'kwargs': {'tz': str(_requestZone)}} if _requestZone is not None else {}


WMOCodes = {
	0:  {'description': 'Clear', 'icon': 'wi:day-sunny'},
	1:  {'description': 'Light clouds', 'icon': 'wi:day-sunny-overcast'},
	2:  {'description': 'Partly cloudy', 'icon': 'wi:day-sunny-overcast'},
	3:  {'description': 'Overcast', 'icon': 'wi:cloudy'},
	45: {'description': 'Fog', 'icon': 'wi:fog'},
	48: {'description': 'Depositing rime fog', 'icon': 'wi:fog'},
	51: {'description': 'Light Drizzle', 'icon': 'wi:sprinkle'},
	53: {'description': 'Drizzle', 'icon': 'wi:sprinkle'},
	55: {'description': 'Heavy Drizzle', 'icon': 'wi:showers'},
	56: {'description': 'Freezing Drizzle', 'icon': 'wi:sleet'},
	57: {'description': 'Heavy Freezing Drizzle', 'icon': 'wi:sleet'},
	61: {'description': 'Light Rain', 'icon': 'wi:showers'},
	63: {'description': 'Rain', 'icon': 'wi:rain'},
	65: {'description': 'Heavy Rain', 'icon': 'wi:rain'},
	66: {'description': 'Light Freezing Rain', 'icon': 'wi:sleet'},
	67: {'description': 'Freezing Rain', 'icon': 'wi:sleet'},
	71: {'description': 'Light Snowfall', 'icon': 'wi:snow'},
	73: {'description': 'Snowfall', 'icon': 'wi:snow'},
	75: {'description': 'Heavy Snowfall', 'icon': 'wi:snow'},
	77: {'description': 'Snow grains', 'icon': 'wi:snow'},
	80: {'description': 'Light Rain showers', 'icon': 'wi:showers'},
	81: {'description': 'Rain showers', 'icon': 'wi:rain'},
	82: {'description': 'Heavy Rain showers', 'icon': 'wi:rain'},
	85: {'description': 'Light Snow showers', 'icon': 'wi:showers'},
	86: {'description': 'Heavy Snow showers', 'icon': 'wi:showers'},
	95: {'description': 'Thunderstorm', 'icon': 'wi:thunderstorm'},
	96: {'description': 'Thunderstorm with light hail', 'icon': 'wi:thunderstorm'},
	99: {'description': 'Thunderstorm with heavy hail', 'icon': 'wi:thunderstorm'}
}

schema = {
	'environment':                                  {'timeseriesOnly': True},
	'environment.clouds.cover.cover':               {
		'type':           'cloudcover',
		'sourceUnit':     '%',
		'title':          'Cloud Cover',
		'description':    'Cloud Coverage',
		'sourceKey':      'cloudcover',
		'timeseriesOnly': True,
	},
	'environment.clouds.cover.high':                {
		'type':           'cloudcover',
		'sourceUnit':     '%',
		'title':          'Cloud Cover High',
		'description':    'Cloud cover high',
		'sourceKey':      'cloudcover_high',
		'timeseriesOnly': True,
	},
	'environment.clouds.cover.low':                 {
		'type':           'cloudcover',
		'sourceUnit':     '%',
		'title':          'Cloud Cover Low',
		'description':    'Cloud cover low',
		'sourceKey':      'cloudcover_low',
		'timeseriesOnly': True,
	},
	'environment.clouds.cover.mid':                 {
		'type':           'cloudcover',
		'sourceUnit':     '%',
		'title':          'Cloud Cover Mid',
		'description':    'Cloud cover mid',
		'sourceKey':      'cloudcover_mid',
		'timeseriesOnly': True,
	},
	'environment.condition.weatherCode':            {
		'type':           'WeatherCode',
		'sourceUnit':     'WeatherCode',
		'title':          'Weather code',
		'description':    'Weather code',
		'sourceKey':      'weathercode',
		'timeseriesOnly': True,
	},
	'environment.condition.icon':                   {
		'type':        'icon',
		'sourceUnit':  'int',
		'title':       'Condition Icon',
		'description': 'Condition Icon',
		'dataKey':     'environment.condition.weatherCode',
		'iconType':    'glyph',
		'aliases':     '@conditionIcon',
	},
	'environment.condition.condition':              {
		'type':        'WeatherCode',
		'sourceUnit':  'int',
		'title':       'Condition',
		'description': 'Condition',
		'dataKey':     'environment.condition.weatherCode',
		'aliases':     '@condition',
	},
	'environment.airQuality.index':                 {
		'type':           'AQI',
		'sourceUnit':     'int',
		'title':          'Air Quality Index',
		'description':    'US air quality index',
		'sourceKey':      'us_aqi',
		'timeseriesOnly': True,
	},
	'environment.airQuality.pm25':                  {
		'type':           'WeatherCode',
		'sourceUnit':     'int',
		'title':          'PM2.5',
		'description':    'Fine particles, micrograms per cubic metre',
		'sourceKey':      'pm2_5',
		'timeseriesOnly': True,
	},
	'environment.airQuality.pm10':                  {
		'type':           'WeatherCode',
		'sourceUnit':     'int',
		'title':          'PM10',
		'description':    'Coarse particles, micrograms per cubic metre',
		'sourceKey':      'pm10',
		'timeseriesOnly': True,
	},
	'environment.airQuality.aerosol':               {
		'type':           'WeatherCode',
		'sourceUnit':     'int',
		'title':          'Aerosol optical depth',
		'description':    'How much smoke, dust and haze the whole air column holds (0 clear, 1 thick)',
		'sourceKey':      'aerosol_optical_depth',
		'timeseriesOnly': True,
	},
	'environment.airQuality.dust':                  {
		'type':           'WeatherCode',
		'sourceUnit':     'int',
		'title':          'Dust',
		'description':    'Dust, micrograms per cubic metre',
		'sourceKey':      'dust',
		'timeseriesOnly': True,
	},
	'environment.airQuality.carbonMonoxide': {
		'type':           'WeatherCode',
		'sourceUnit':     'int',
		'title':          'Carbon monoxide',
		'description':    'Carbon monoxide, micrograms per cubic metre near the ground',
		'sourceKey':      'carbon_monoxide',
		'timeseriesOnly': True,
	},
	'environment.airQuality.nitrogenDioxide': {
		'type':           'WeatherCode',
		'sourceUnit':     'int',
		'title':          'Nitrogen dioxide',
		'description':    'Nitrogen dioxide, micrograms per cubic metre near the ground',
		'sourceKey':      'nitrogen_dioxide',
		'timeseriesOnly': True,
	},
	'environment.airQuality.sulphurDioxide': {
		'type':           'WeatherCode',
		'sourceUnit':     'int',
		'title':          'Sulphur dioxide',
		'description':    'Sulphur dioxide, micrograms per cubic metre near the ground',
		'sourceKey':      'sulphur_dioxide',
		'timeseriesOnly': True,
	},
	'environment.airQuality.ozone': {
		'type':           'WeatherCode',
		'sourceUnit':     'int',
		'title':          'Ozone',
		'description':    'Ozone, micrograms per cubic metre near the ground',
		'sourceKey':      'ozone',
		'timeseriesOnly': True,
	},
	'environment.humidity.humidity':                {
		'type':        'humidity',
		'sourceUnit':  '%',
		'title':       'Humidity',
		'description': 'Relative humidity at 2m height',
		'sourceKey':   'relativehumidity_2m',
	},
	'environment.light.irradiance.daily':           {
		'type':        'radiation',
		'sourceUnit':  'MJ/m^2',
		'title':       'Total Shortwave Radiation',
		'description': 'Total shortwave radiation for the day',
		'sourceKey':   'shortwave_radiation_sum',
	},
	'environment.light.irradiance.diffuse':         {
		'type':           'irradiance',
		'sourceUnit':     'W/m^2',
		'title':          'Diffuse radiation',
		'description':    'Diffuse radiation',
		'sourceKey':      'diffuse_radiation',
		'timeseriesOnly': True,
	},
	'environment.light.irradiance.diffuseNormal':   {
		'type':        'irradiance',
		'sourceUnit':  'W/m^2',
		'title':       'Diffuse normal irradiance',
		'description': 'Diffuse normal irradiance',
		'sourceKey':   'diffuse_normal_irradiance',
	},
	'environment.light.irradiance.direct':          {
		'type':           'irradiance',
		'sourceUnit':     'W/m^2',
		'title':          'Direct radiation',
		'description':    'Direct radiation',
		'sourceKey':      'direct_radiation',
		'timeseriesOnly': True,
	},
	'environment.light.irradiance.directNormal':    {
		'type':        'irradiance',
		'sourceUnit':  'W/m^2',
		'title':       'Direct normal irradiance',
		'description': 'Direct normal irradiance',
		'sourceKey':   'direct_normal_irradiance',
	},
	'environment.light.irradiance.global':          {
		'type':           'irradiance',
		'sourceUnit':     'W/m^2',
		'title':          'Global irradiance',
		'description':    'Global irradiance',
		'sourceKey':      'global_irradiance',
		'timeseriesOnly': True,
	},
	'environment.light.irradiance.irradiance':      {
		'type':           'irradiance',
		'sourceUnit':     'W/m^2',
		'title':          'Shortwave radiation',
		'description':    'Shortwave radiation',
		'sourceKey':      'shortwave_radiation',
		'timeseriesOnly': True,
	},
	'environment.light.sunrise':                    {
		'type':           'datetime',
		'sourceUnit':     'ISO8601',
		'format':         '%Y-%m-%dT%H:%M',
		'title':          'Sunrise',
		'description':    'Sunrise',
		'sourceKey':      'sunrise',
		**_zoneKwargs(),
		'timeseriesOnly': True,
	},
	'environment.light.sunset':                     {
		'type':           'datetime',
		'sourceUnit':     'ISO8601',
		'format':         '%Y-%m-%dT%H:%M',
		'title':          'Sunset',
		'description':    'Sunset',
		'sourceKey':      'sunset',
		**_zoneKwargs(),
		'timeseriesOnly': True,
	},
	'environment.precipitation.daily':              {
		'type':           'precipitationDaily',
		'sourceUnit':     ['mm', 'day'],
		'title':          'Precipitation Daily',
		'description':    'Precipitation daily',
		'sourceKey':      'precipitation_sum',
		'timeseriesOnly': True,
	},
	'environment.precipitation.showers':            {
		'type':           'precipitationHourly',
		'sourceUnit':     ['mm', 'hr'],
		'title':          'Showers',
		'description':    'Showers',
		'sourceKey':      'showers',
		'timeseriesOnly': True,
	},
	'environment.precipitation.rain':               {
		'type':           'precipitationHourly',
		'sourceUnit':     ['mm', 'hr'],
		'title':          'Rain',
		'description':    'Rain',
		'sourceKey':      'rain',
		'timeseriesOnly': True,
	},
	'environment.precipitation.show':               {
		'type':           'precipitationHourly',
		# Open-Meteo reports snowfall in centimetres, whatever the other precipitation fields are
		'sourceUnit':     ['cm', 'hr'],
		'title':          'Snow',
		'description':    'Snow',
		'sourceKey':      'snowfall',
		'timeseriesOnly': True,
	},
	'environment.precipitation.showersDaily':       {
		'type':           'precipitationDaily',
		'sourceUnit':     ['mm', 'day'],
		'title':          'Showers Daily',
		'description':    'Showers Daily',
		'sourceKey':      'showers_sum',
		'timeseriesOnly': True,
	},
	'environment.precipitation.rainDaily':          {
		'type':           'precipitationDaily',
		'sourceUnit':     ['mm', 'day'],
		'title':          'Rain Daily',
		'description':    'Rain Daily',
		'sourceKey':      'rain_sum',
		'timeseriesOnly': True,
	},
	'environment.precipitation.showDaily':          {
		'type':           'precipitationDaily',
		'sourceUnit':     ['cm', 'day'],
		'title':          'Snow Daily',
		'description':    'Snow Daily',
		'sourceKey':      'snowfall_sum',
		'timeseriesOnly': True,
	},
	'environment.precipitation.precipitation':      {
		'type':           'precipitationHourly',
		'sourceUnit':     ['mm', 'hr'],
		'title':          'Precipitation',
		'description':    'Precipitation',
		'sourceKey':      'precipitation',
		'timeseriesOnly': True,
	},
	'environment.precipitation.snowDepth':          {
		'type':           'precipitation',
		'sourceUnit':     'm',
		'title':          'Snow depth',
		'description':    'Snow depth',
		'sourceKey':      'snow_depth',
		'timeseriesOnly': True,
	},
	'environment.precipitation.time':               {
		'type':           'time',
		'sourceUnit':     'hr',
		'title':          'Precipitation Time',
		'description':    'Precipitation time',
		'sourceKey':      'precipitation_hours',
		'timeseriesOnly': True,
	},
	'environment.pressure.pressure':                {
		'type':        'pressure',
		'sourceUnit':  'hPa',
		'title':       'Pressure',
		'description': 'Pressure at 2m height',
		'sourceKey':   'pressure_msl',
	},
	'environment.pressure.surface':                 {
		'type':        'pressure',
		'sourceUnit':  'hPa',
		'title':       'Pressure',
		'description': 'Pressure at 2m height',
		'sourceKey':   'surface_pressure',
	},
	'environment.pressure.vaporPressureDeficit':    {
		'type':           'pressure',
		'sourceUnit':     'kPa',
		'title':          'Vapor Pressure Deficit',
		'description':    'Vapor pressure deficit',
		'sourceKey':      'vapor_pressure_deficit',
		'timeseriesOnly': True,
	},
	'environment.soil.freezingLevelHeight':         {
		'type':           'length',
		'sourceUnit':     'm',
		'title':          'Freezing level height',
		'description':    'Freezing level height',
		'sourceKey':      'freezinglevel_height',
		'timeseriesOnly': True,
	},
	'environment.soil.moisture.moisture':           {
		'type':           'soil',
		'sourceUnit':     '%%',
		# Open-Meteo gives m³/m³, a share of one: 0.31 is 31%, not 0.31%.
		'kwargs':         {'isPercentage': False},
		'title':          'Soil Moisture',
		'description':    'Soil moisture',
		'sourceKey':      'soil_moisture_0_1cm',
		'timeseriesOnly': True,
	},
	'environment.soil.moisture.1-3cm':              {
		'type':           'soil',
		'sourceUnit':     '%%',
		# Open-Meteo gives m³/m³, a share of one: 0.31 is 31%, not 0.31%.
		'kwargs':         {'isPercentage': False},
		'title':          'Soil Moisture [1-3cm]',
		'description':    'Soil moisture at 1-3cm depth',
		'sourceKey':      'soil_moisture_1_3cm',
		'timeseriesOnly': True,
	},
	'environment.soil.moisture.3-9cm':              {
		'type':           'soil',
		'sourceUnit':     '%%',
		# Open-Meteo gives m³/m³, a share of one: 0.31 is 31%, not 0.31%.
		'kwargs':         {'isPercentage': False},
		'title':          'Soil Moisture [3-9cm]',
		'description':    'Soil moisture at 3-9cm depth',
		'sourceKey':      'soil_moisture_3_9cm',
		'timeseriesOnly': True,
	},
	'environment.soil.moisture.9-27cm':             {
		'type':           'soil',
		'sourceUnit':     '%%',
		# Open-Meteo gives m³/m³, a share of one: 0.31 is 31%, not 0.31%.
		'kwargs':         {'isPercentage': False},
		'title':          'Soil Moisture [9-27cm]',
		'description':    'Soil moisture at 9-27cm depth',
		'sourceKey':      'soil_moisture_9_27cm',
		'timeseriesOnly': True,
	},
	'environment.soil.moisture.27-81cm':            {
		'type':           'soil',
		'sourceUnit':     '%%',
		# Open-Meteo gives m³/m³, a share of one: 0.31 is 31%, not 0.31%.
		'kwargs':         {'isPercentage': False},
		'title':          'Soil Moisture [27-81cm]',
		'description':    'Soil moisture at 27-81cm depth',
		'sourceKey':      'soil_moisture_27_81cm',
		'timeseriesOnly': True,
	},
	'environment.soil.moisture.evapotranspiration': {
		'type':           'rate',
		'sourceUnit':     ['mm', 'hr'],
		'title':          'Evapotranspiration',
		'description':    'Evapotranspiration',
		'sourceKey':      'evapotranspiration',
		'timeseriesOnly': True,
	},
	'environment.soil.temperature.6cm':             {
		'type':           'soil',
		'sourceUnit':     'c',
		'title':          'Soil Temperature [6cm]',
		'description':    'Soil temperature at 6cm depth',
		'sourceKey':      'soil_temperature_6cm',
		'timeseriesOnly': True,
	},
	'environment.soil.temperature.18cm':            {
		'type':           'soil',
		'sourceUnit':     'c',
		'title':          'Soil Temperature [12cm]',
		'description':    'Soil temperature at 18cm depth',
		'sourceKey':      'soil_temperature_18cm',
		'timeseriesOnly': True,
	},
	'environment.soil.temperature.54cm':            {
		'type':           'soil',
		'sourceUnit':     'c',
		'title':          'Soil Temperature [54cm]',
		'description':    'Soil temperature at 54cm depth',
		'sourceKey':      'soil_temperature_54cm',
		'timeseriesOnly': True,
	},
	'environment.soil.temperature.temperature':     {
		'type':           'soil',
		'sourceUnit':     'c',
		'title':          'Soil Temperature',
		'description':    'Soil temperature',
		'sourceKey':      'soil_temperature_0cm',
		'timeseriesOnly': True,
	},
	'environment.temperature.dewpoint':             {
		'type':        'temperature',
		'sourceUnit':  'c',
		'title':       'Dew Point',
		'description': 'Dew Point at 2m height',
		'sourceKey':   'dewpoint_2m',
	},
	'environment.temperature.feelsLike':            {
		'type':        'temperature',
		'sourceUnit':  'c',
		'title':       'Feels Like',
		'description': 'Apparent temperature at 2m height',
		'sourceKey':   'apparent_temperature',
	},
	'environment.temperature.feelsLikeHigh':        {
		'type':           'temperature',
		'sourceUnit':     'c',
		'title':          'Feels Like High',
		'description':    'Feels like high',
		'sourceKey':      'apparent_temperature_max',
		'timeseriesOnly': True,
	},
	'environment.temperature.feelsLikeLow':         {
		'type':           'temperature',
		'sourceUnit':     'c',
		'title':          'Feels Like Low',
		'description':    'Feels like low',
		'sourceKey':      'apparent_temperature_min',
		'timeseriesOnly': True,
	},
	'environment.temperature.high':                 {
		'type':           'temperature',
		'sourceUnit':     'c',
		'title':          'Temperature High',
		'description':    'Temperature high',
		'sourceKey':      'temperature_2m_max',
		'timeseriesOnly': True,
	},
	'environment.temperature.low':                  {
		'type':           'temperature',
		'sourceUnit':     'c',
		'title':          'Temperature Low',
		'description':    'Temperature low',
		'sourceKey':      'temperature_2m_min',
		'timeseriesOnly': True,
	},
	'environment.temperature.temperature':          {
		'type':        'temperature',
		'sourceUnit':  'c',
		'title':       'Temperature',
		'description': 'Temperature at 2m height',
		'sourceKey':   'temperature_2m',
	},
	'environment.wind.direction.80m':               {
		'type':           'direction',
		'sourceUnit':     'º',
		'title':          'Wind Direction [80m]',
		'description':    'Wind direction at 80m height',
		'sourceKey':      'winddirection_80m',
		'timeseriesOnly': True,
	},
	'environment.wind.direction.120m':              {
		'type':           'direction',
		'sourceUnit':     'º',
		'title':          'Wind Direction [120m]',
		'description':    'Wind direction at 120m height',
		'sourceKey':      'winddirection_120m',
		'timeseriesOnly': True,
	},
	'environment.wind.direction.180m':              {
		'type':           'direction',
		'sourceUnit':     'º',
		'title':          'Wind Direction [180m]',
		'description':    'Wind direction at 180m height',
		'sourceKey':      'winddirection_180m',
		'timeseriesOnly': True,
	},
	'environment.wind.direction.direction':         {
		'type':           'direction',
		'sourceUnit':     'º',
		'title':          'Wind Direction',
		'description':    'Wind direction at 10m height',
		'sourceKey':      'winddirection_10m',
		'timeseriesOnly': True,
	},
	'environment.wind.direction.dominant':          {
		'type':           'direction',
		'sourceUnit':     'º',
		'title':          'Wind Direction',
		'description':    'Wind direction',
		'sourceKey':      'winddirection_10m_dominant',
		'timeseriesOnly': True,
	},
	'environment.wind.speed.80m':                   {
		'type':           'wind',
		'sourceUnit':     ['km', 'hr'],
		'title':          'Wind Speed [80m]',
		'description':    'Wind speed at 80m height',
		'sourceKey':      'windspeed_80m',
		'timeseriesOnly': True,
	},
	'environment.wind.speed.120m':                  {
		'type':           'wind',
		'sourceUnit':     ['km', 'hr'],
		'title':          'Wind Speed [120m]',
		'description':    'Wind speed at 120m height',
		'sourceKey':      'windspeed_120m',
		'timeseriesOnly': True,
	},
	'environment.wind.speed.180m':                  {
		'type':           'wind',
		'sourceUnit':     ['km', 'hr'],
		'title':          'Wind Speed [180m]',
		'description':    'Wind speed at 180m height',
		'sourceKey':      'windspeed_180m',
		'timeseriesOnly': True,
	},
	'environment.wind.speed.gust':                  {
		'type':           'wind',
		'sourceUnit':     ['km', 'hr'],
		'title':          'Wind Gusts',
		'description':    'Wind gusts at 10m height',
		'sourceKey':      'windgusts_10m',
		'timeseriesOnly': True,
	},
	'environment.wind.speed.gustMax':               {
		'type':           'wind',
		'sourceUnit':     ['km', 'hr'],
		'title':          'Wind Gusts Max',
		'description':    'Max wind gusts for the day at 10m height',
		'sourceKey':      'windgusts_10m_max',
		'timeseriesOnly': True,
	},
	'environment.wind.speed.gustMin':               {
		'type':           'wind',
		'sourceUnit':     ['km', 'hr'],
		'title':          'Wind Gusts Min',
		'description':    'Min wind gusts for the day at 10m height',
		'sourceKey':      'windgusts_10m_min',
		'timeseriesOnly': True,
	},
	'environment.wind.speed.max':                   {
		'type':           'wind',
		'sourceUnit':     ['km', 'hr'],
		'title':          'Wind Speed Max',
		'description':    'Wind speed max',
		'sourceKey':      'windspeed_10m_max',
		'timeseriesOnly': True,
	},
	'environment.wind.speed.min':                   {
		'type':           'wind',
		'sourceUnit':     ['km', 'hr'],
		'title':          'Wind Speed Min',
		'description':    'Wind speed min',
		'sourceKey':      'windspeed_10m_min',
		'timeseriesOnly': True,
	},
	'environment.wind.speed.speed':                 {
		'type':           'wind',
		'sourceUnit':     ['km', 'hr'],
		'title':          'Wind Speed',
		'description':    'Wind speed at 10m height',
		'sourceKey':      'windspeed_10m',
		'timeseriesOnly': True,
	},
	'timestamp':                                    {
		'type':        'datetime',
		'sourceUnit':  'ISO8601',
		'format':      {'hourly': '%Y-%m-%dT%H:%M', 'daily': '%Y-%m-%d'},
		'title':       'Time',
		'description': 'Time',
		'sourceKey':   'time',
		**_zoneKwargs(),
		tsk.metaData:  '@timestamp',
	},
	'dataMaps':                                     {'forecast': {'daily': 'daily', 'hourly': 'hourly'}, 'air_quality': {'hourly': 'hourly'}},
	'aliases':                                      {
		'@conditionIcon': {k: v['icon'] for k, v in WMOCodes.items()},
		'@condition':     {k: v['description'] for k, v in WMOCodes.items()},
	},
}

basicParams = [
	'temperature_2m',
	'relativehumidity_2m',
	'dewpoint_2m',
	'apparent_temperature',
	'pressure_msl',
	'surface_pressure',
	'cloudcover',
	'windspeed_10m',
	'winddirection_10m',
	'windgusts_10m',
	'shortwave_radiation',
	'direct_radiation',
	'diffuse_radiation',
	'precipitation',
	'rain',
	'showers',
	'snowfall',
	'weathercode',
	'snow_depth',
	'soil_moisture_0_1cm'
]
allParams = [
	*basicParams,
	'cloudcover_low',
	'cloudcover_mid',
	'cloudcover_high',
	'windspeed_80m',
	'windspeed_120m',
	'windspeed_180m',
	'winddirection_80m',
	'winddirection_120m',
	'winddirection_180m',
	'direct_normal_irradiance',
	'vapor_pressure_deficit',
	'evapotranspiration',
	'freezinglevel_height',
	'soil_temperature_0cm',
	'soil_temperature_6cm',
	'soil_temperature_18cm',
	'soil_temperature_54cm',
	'soil_moisture_1_3cm',
	'soil_moisture_3_9cm',
	'soil_moisture_9_27cm',
	'soil_moisture_27_81cm'
]
dailyParams = [
	'weathercode',
	'temperature_2m_max',
	'temperature_2m_min',
	'apparent_temperature_max',
	'apparent_temperature_min',
	'sunrise',
	'sunset',
	'precipitation_sum',
	'rain_sum',
	'showers_sum',
	'snowfall_sum',
	'precipitation_hours',
	'windspeed_10m_max',
	'windgusts_10m_max',
	'winddirection_10m_dominant',
	'shortwave_radiation_sum'
]
air_quality_params = [
	'pm10',
	'pm2_5',
	'carbon_monoxide',
	'nitrogen_dioxide',
	'sulphur_dioxide',
	'ozone',
	'aerosol_optical_depth',
	'dust',
	'us_aqi',
]
air_quality_eu_only_params = [
	'alder_pollen',
	'birch_pollen',
	'grass_pollen',
	'mugwort_pollen',
	'olive_pollen',
	'ragweed_pollen'
]


class OpenMeteoURLs(URLs, base='api.open-meteo.com/v1'):
	# forecast_days defaults to 7 when omitted, which is what this plugin had
	# been silently getting. 16 is the API maximum for the standard forecast
	# endpoint; verified live that every param below is still returned at that
	# length (17 daily entries with past_days=1, 408 hourly points).
	params = {
		'latitude': userConfig.lat, 'longitude': userConfig.lon, 'timezone': str(_requestZone),
		'past_days': 1, 'forecast_days': 16,
	}
	forecast = Endpoint(url='forecast', params={'hourly': allParams, 'daily': dailyParams})


class OpenMeteoAirURLs(URLs, base='air-quality-api.open-meteo.com/v1'):
	# The air quality service is a sibling host. Its forecast reaches 7 days at most.
	params = {'latitude': userConfig.lat, 'longitude': userConfig.lon, 'timezone': str(_requestZone), 'past_days': 1, 'forecast_days': 4}
	air_quality = Endpoint(url='air-quality', params={'hourly': air_quality_params})


class OpenMeteo(REST, realtime=False, hourly=True, daily=True, recorded=True):
	urls = OpenMeteoURLs()
	airUrls = OpenMeteoAirURLs()
	schema = schema
	name = 'OpenMeteo'
	sourcePriority = 10
	refreshPeriod = timedelta(minutes=15)
	requestTimer: ScheduledEvent

	__defaultConfig__ = f"""
	[plugin]
	enabled = "@ask(bool:True).message(Enable OpenMeteo Plugin?)"
	"""

	def __init__(self, *args, **kwargs):
		super(OpenMeteo, self).__init__(*args, **kwargs)

	def start(self):
		self.pluginLog.info('OpenMeteo: starting')
		if self.running:
			self.pluginLog.info('OpenMeteo: already running')
			return

		loop = self.loop

		async def async_bootstrap():
			self.pluginLog.info('OpenMeteo: started')
			await self.future
			self.pluginLog.info('OpenMeteo: starting shutdown')

		def bootstrap():
			self.requestTimer = ScheduledEvent(timedelta(minutes=15), self.getForecast, loop=loop).start()
			self._task = async_bootstrap()
			self.loop.run_until_complete(self._task)
			self.stop()
			del self.loop
			del self.future
			self.pluginLog.info('OpenMeteo: shutdown complete')

		self.loop.run_in_executor(None, bootstrap)

		return self

	async def asyncStart(self):
		self.loop.call_soon(self.start)

	def stop(self):
		self.pluginLog.info('OpenMeteo: stopping')
		if not self.running:
			self.pluginLog.info('OpenMeteo: not running')
			return
		self.requestTimer.stop()
		asyncio.run_coroutine_threadsafe(self.asyncStop(), self.loop)
		self.pluginLog.info('OpenMeteo: stopped')

	async def asyncStop(self):
		self.future.set_result(True)
		self.future.cancel()
		self.loop.stop()

	_lastForecast: datetime | None = None

	def _forecastAge(self) -> str:
		if self._lastForecast is None:
			return 'no forecast has arrived yet'
		return f'last good forecast {(datetime.now() - self._lastForecast).total_seconds() / 3600:.1f}h ago'

	async def getForecast(self):
		try:
			data = await self.getData(self.urls.forecast)
		except APIError as e:
			self.pluginLog.warning(f'OpenMeteo: no data received, {self._forecastAge()} ({e})')
			return
		except Exception as e:
			# Anything else (a timeout, a dropped connection) used to end this task unseen
			# and leave the old forecast on the graph with nothing in the log.
			self.pluginLog.error(f'OpenMeteo: forecast request failed with {type(e).__name__}, {self._forecastAge()}: {e}')
			return
		self._lastForecast = datetime.now()
		data['source'] = [self.name, self.urls.forecast]
		self.loop.create_task(self.hourly.asyncUpdate(data))
		self.loop.create_task(self.daily.asyncUpdate(data))
		await self.getAirQuality()

	async def getAirQuality(self):
		"""Particles and aerosol for the same place, which colour dawn and dusk. A failure here never costs the forecast."""
		try:
			data = await self.getData(self.airUrls.air_quality)
		except Exception as e:
			self.pluginLog.warning(f'OpenMeteo: no air quality received ({type(e).__name__}: {e})')
			return
		data['source'] = [self.name, self.airUrls.air_quality]
		self.loop.create_task(self.hourly.asyncUpdate(data))


__plugin__ = OpenMeteo
