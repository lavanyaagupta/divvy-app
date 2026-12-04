-- Mirror of the relational model loaded in RDS (Part A slide 14, 3NF).
CREATE TABLE bike_type (
  bike_type_id   smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  bike_type_name varchar(50) NOT NULL UNIQUE);
CREATE TABLE rider_type (
  rider_type_id   smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  rider_type_name varchar(50) NOT NULL UNIQUE);
CREATE TABLE station (
  station_id   varchar(50) PRIMARY KEY,
  station_name varchar(100),
  latitude     numeric(9,6),
  longitude    numeric(9,6),
  capacity     int,
  region       varchar(50));
CREATE TABLE station_alias (
  source_system     varchar(50) NOT NULL,
  source_station_id varchar(50) NOT NULL,
  station_id        varchar(50) NOT NULL REFERENCES station(station_id),
  PRIMARY KEY (source_system, source_station_id));
CREATE TABLE weather_hourly (
  weather_hour timestamptz PRIMARY KEY,
  temp_c numeric, precip_mm numeric, wind_kph numeric, condition varchar(50));
CREATE TABLE trip (
  ride_id          varchar(50) PRIMARY KEY,
  bike_type_id     smallint REFERENCES bike_type(bike_type_id),
  rider_type_id    smallint REFERENCES rider_type(rider_type_id),
  start_station_id varchar(50) REFERENCES station(station_id),
  end_station_id   varchar(50) REFERENCES station(station_id),
  started_at       timestamptz NOT NULL,
  ended_at         timestamptz NOT NULL);
CREATE TABLE status_snapshot (
  station_id       varchar(50) NOT NULL REFERENCES station(station_id),
  snapshot_ts      timestamptz NOT NULL,
  bikes_available  int, ebikes_available int, docks_available int,
  PRIMARY KEY (station_id, snapshot_ts));
