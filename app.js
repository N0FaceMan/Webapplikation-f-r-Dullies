/* global $, Highcharts, L */

$(function () {
  "use strict";

  // Lenzburg wird für Wetter, Ladestationen und die Startposition der Karte
  // gemeinsam verwendet, damit alle drei Funktionen auf denselben Ort zeigen.
  const LENZBURG = {
    name: "Lenzburg",
    lat: 47.3885,
    lon: 8.1750,
    zoom: 14
  };

  const API = {
    cat: "https://api.thecatapi.com/v1/images/search",
    bitcoin: "https://api.coingecko.com/api/v3/simple/price",
    weather: "https://api.open-meteo.com/v1/forecast",
    charging: "https://data.geo.admin.ch/ch.bfe.ladestellen-elektromobilitaet/data/ch.bfe.ladestellen-elektromobilitaet.json",
    geoSearch: "https://api3.geo.admin.ch/rest/services/api/SearchServer",
    highchartsFallback: "https://code.highcharts.com/highcharts.js",
    raceRoomLeaderboard: "/api/raceroom-leaderboard",
    raceRoomReader: "https://r.jina.ai/http://game.raceroomracing.com/multiplayer-rankings",
    redditSearch: "/api/reddit-search",
    brainrotMeme: "/api/brainrot-meme",
    brainrotFallback: "https://meme-api.com/gimme/ItalianBrainrot",
    memeApiBase: "https://meme-api.com/gimme"
  };

  let chargingStationsPromise = null;
  let currentStations = [];
  let map = null;
  let placeMarker = null;
  let stationLayer = null;
  let stationMarkers = new Map();
  let highchartsLoadPromise = null;
  let redditResults = [];
  let redditPage = 1;
  const REDDIT_PAGE_SIZE = 10;

  function formattedUpdateTime(date = new Date()) {
    return new Intl.DateTimeFormat("de-CH", {
      dateStyle: "short",
      timeStyle: "short"
    }).format(date);
  }

  function dataMeta(source, date = new Date()) {
    return $("<p>", {
      class: "data-meta mb-0",
      text: `${source} · aktualisiert ${formattedUpdateTime(date)}`
    });
  }

  function showLoading($result, message) {
    $result.empty().append(
      $("<p>", {
        class: "result-message result-loading mb-0",
        role: "status"
      }).append(
        $("<span>", {
          class: "spinner-border spinner-border-sm",
          "aria-hidden": "true"
        }),
        $("<span>", { text: message })
      )
    );
  }

  function showError($result, message) {
    $result.empty().append(
      $("<p>", {
        class: "result-message result-error mb-0",
        role: "alert",
        text: message
      })
    );
  }

  function beginRequest($button, loadingText) {
    if (!$button.data("original-text")) {
      $button.data("original-text", $button.text());
    }

    $button.prop("disabled", true).text(loadingText);
  }

  function endRequest($button) {
    $button.prop("disabled", false).text($button.data("original-text"));
  }

  function requestErrorMessage(xhr) {
    if (xhr && xhr.status === 429) {
      return "Die API hat zu viele Anfragen erhalten. Bitte in einem Moment erneut versuchen.";
    }

    if (xhr && xhr.status === 404) {
      return "Die angefragten Daten wurden nicht gefunden.";
    }

    if (xhr && xhr.status >= 500) {
      return "Der Datendienst ist momentan nicht erreichbar. Bitte später erneut versuchen.";
    }

    if (xhr && xhr.status) {
      return `Die Daten konnten nicht geladen werden (HTTP ${xhr.status}).`;
    }

    return "Keine Verbindung zum Datendienst. Bitte Internetverbindung prüfen und erneut versuchen.";
  }

  function loadCat() {
    const $button = $("#btn-cat");
    const $result = $("#cat-result");

    beginRequest($button, "Wird geladen …");
    showLoading($result, "Ein Katzenbild wird gesucht …");

    $.getJSON(API.cat)
      .done(function (data) {
        if (!Array.isArray(data) || !data[0] || !data[0].url) {
          showError($result, "Die Katzen-API hat kein Bild zurückgegeben.");
          return;
        }

        const $image = $("<img>", {
          class: "cat-image",
          src: data[0].url,
          alt: "Zufällig geladenes Katzenbild"
        });

        $image.on("error", function () {
          showError($result, "Das geladene Katzenbild konnte nicht angezeigt werden.");
        });

        $result.empty().append($image, dataMeta("Quelle: The Cat API"));
      })
      .fail(function (xhr) {
        showError($result, requestErrorMessage(xhr));
      })
      .always(function () {
        endRequest($button);
      });
  }

  function loadBrainrotMeme() {
    const query = "Italian Brainrot";
    const $button = $("#btn-brainrot");
    const $result = $("#brainrot-result");

    beginRequest($button, "Wird geladen …");
    showLoading($result, "Ein Brainrot-Meme wird gesucht …");

    const giphyRequest = $.ajax({
      url: API.brainrotMeme,
      dataType: "json",
      cache: false,
      data: { q: query }
    }).then(function (payload) {
      return {
        meme: payload && payload.result,
        source: "Powered by GIPHY",
        updatedAt: payload && payload.updatedAt
      };
    }, function () {
      return $.ajax({
        url: API.brainrotFallback,
        dataType: "json",
        cache: false
      }).then(function (payload) {
        if (!payload || !payload.url || payload.nsfw || payload.spoiler) {
          return $.Deferred().reject({
            status: 502,
            responseJSON: { error: "Die alternative Meme-Quelle hat kein geeignetes Bild geliefert." }
          }).promise();
        }

        return {
          meme: {
            imageUrl: payload.url,
            pageUrl: payload.postLink || "https://www.reddit.com/r/ItalianBrainrot/",
            title: payload.title || "Italian Brainrot Meme"
          },
          source: "Quelle: r/ItalianBrainrot via Meme_Api",
          updatedAt: new Date().toISOString()
        };
      });
    });

    giphyRequest
      .done(function (result) {
        const meme = result && result.meme;
        if (!meme || !meme.imageUrl) {
          showError($result, "Es wurde kein passendes Brainrot-Meme gefunden.");
          return;
        }

        const $image = $("<img>", {
          class: "brainrot-image",
          src: meme.imageUrl,
          alt: meme.title || `Italian Brainrot Meme zu ${query}`
        });
        const $link = $("<a>", {
          class: "brainrot-link",
          href: meme.pageUrl || "https://giphy.com/",
          target: "_blank",
          rel: "noopener noreferrer",
          "aria-label": `${meme.title || "Italian Brainrot Meme"} an der Quelle öffnen`
        }).append($image);

        $image.on("error", function () {
          showError($result, "Das geladene Brainrot-Meme konnte nicht angezeigt werden.");
        });

        $result.empty().append(
          $link,
          $("p", { class: "brainrot-caption mb-0", text: meme.title || query }),
          dataMeta(result.source, result.updatedAt ? new Date(result.updatedAt) : new Date())
        );
      })
      .fail(function (xhr) {
        const message = xhr && xhr.responseJSON && xhr.responseJSON.error
          ? xhr.responseJSON.error
          : requestErrorMessage(xhr);
        showError($result, message);
      })
      .always(function () {
        endRequest($button);
      });
  }

  function loadGeneralMeme() {
    const category = $("#meme-search-query").val().trim().replace(/^r\//i, "");
    const $button = $("#btn-meme-search");
    const $result = $("#meme-search-result");

    if (!/^[a-zA-Z0-9_]{2,21}$/.test(category)) {
      showError($result, "Bitte eine gültige Meme-Kategorie eingeben, zum Beispiel memes, dankmemes oder wholesomememes.");
      $("#meme-search-query").trigger("focus");
      return;
    }

    beginRequest($button, "Wird gesucht …");
    showLoading($result, `Ein Meme aus r/${category} wird gesucht …`);

    $.ajax({
      url: `${API.memeApiBase}/${encodeURIComponent(category)}`,
      dataType: "json",
      cache: false
    })
      .done(function (payload) {
        if (!payload || !payload.url || payload.nsfw || payload.spoiler) {
          showError($result, "Die Meme-API hat kein geeignetes Bild zurückgegeben.");
          return;
        }

        const title = payload.title || `Meme aus r/${category}`;
        const $image = $("<img>", {
          class: "brainrot-image",
          src: payload.url,
          alt: title
        });
        const $link = $("<a>", {
          class: "brainrot-link",
          href: payload.postLink || `https://www.reddit.com/r/${encodeURIComponent(category)}/`,
          target: "_blank",
          rel: "noopener noreferrer",
          "aria-label": `${title} an der Quelle öffnen`
        }).append($image);

        $image.on("error", function () {
          showError($result, "Das geladene Meme konnte nicht angezeigt werden.");
        });

        $result.empty().append(
          $link,
          $("p", { class: "brainrot-caption mb-0", text: title }),
          dataMeta(`Quelle: r/${payload.subreddit || category} via Meme_Api`)
        );
      })
      .fail(function () {
        showError($result, `Für „${category}“ wurde keine erreichbare Meme-Kategorie gefunden.`);
      })
      .always(function () {
        endRequest($button);
      });
  }

  function loadBitcoinPrice() {
    const $button = $("#btn-bitcoin");
    const $result = $("#bitcoin-result");

    beginRequest($button, "Wird geladen …");
    showLoading($result, "Der aktuelle Bitcoinkurs wird geladen …");

    $.getJSON(API.bitcoin, {
      ids: "bitcoin",
      vs_currencies: "usd,chf"
    })
      .done(function (data) {
        if (!data.bitcoin || !Number.isFinite(data.bitcoin.usd) || !Number.isFinite(data.bitcoin.chf)) {
          showError($result, "Die Bitcoin-API hat keine vollständigen Preise zurückgegeben.");
          return;
        }

        const usd = new Intl.NumberFormat("de-CH", {
          style: "currency",
          currency: "USD",
          maximumFractionDigits: 2
        }).format(data.bitcoin.usd);

        const chf = new Intl.NumberFormat("de-CH", {
          style: "currency",
          currency: "CHF",
          maximumFractionDigits: 2
        }).format(data.bitcoin.chf);

        $result.empty().append(
          $("<p>", { class: "small text-uppercase fw-semibold mb-0", text: "1 Bitcoin" }),
          $("<p>", { class: "price-value", text: usd }),
          $("<p>", { class: "price-value", text: chf }),
          dataMeta("Quelle: CoinGecko")
        );
      })
      .fail(function (xhr) {
        showError($result, requestErrorMessage(xhr));
      })
      .always(function () {
        endRequest($button);
      });
  }

  function loadWeather() {
    requestWeather(LENZBURG, $("#btn-weather"));
  }

  function requestWeather(location, $button, manageButton = true) {
    const $result = $("#weather-result");

    if (manageButton) {
      beginRequest($button, "Wird geladen …");
    }
    showLoading($result, `Die Wetterprognose für ${location.name} wird geladen …`);

    const request = $.getJSON(API.weather, {
      latitude: location.lat,
      longitude: location.lon,
      daily: "temperature_2m_max,temperature_2m_min,precipitation_sum",
      hourly: "temperature_2m,precipitation",
      forecast_days: 5,
      timezone: "Europe/Zurich"
    })
      .done(function (data) {
        if (!data.daily || !data.hourly || !data.daily.time || !data.daily.time.length) {
          showError($result, "Die Wetter-API hat keine vollständige Prognose zurückgegeben.");
          return;
        }

        renderWeatherSummary($result, data, location.name);
        ensureHighcharts()
          .done(function () {
            renderWeatherChart(data);
          })
          .fail(function () {
            showHighchartsError();
          });
      })
      .fail(function (xhr) {
        showError($result, requestErrorMessage(xhr));
      })
      .always(function () {
        if (manageButton) {
          endRequest($button);
        }
      });

    return request;
  }

  function geocodeLocation(searchText) {
    const parameters = {
      searchText: searchText,
      type: "locations",
      limit: 1
    };

    if (/^\d{4}$/.test(searchText)) {
      parameters.origins = "zipcode";
    }

    return $.getJSON(API.geoSearch, parameters).then(function (data) {
      if (!data.results || !data.results.length) {
        return $.Deferred().reject({ status: 404 }).promise();
      }

      const attributes = data.results[0].attrs;
      const lat = Number(attributes.lat);
      const lon = Number(attributes.lon);

      if (!Number.isFinite(lat) || !Number.isFinite(lon)) {
        return $.Deferred().reject({ status: 422 }).promise();
      }

      return {
        name: stripHtml(attributes.label) || searchText,
        lat: lat,
        lon: lon
      };
    });
  }

  function locationInputIsValid(searchText, $input, $feedback) {
    if (!searchText) {
      $feedback.addClass("is-error").text("Bitte eine Schweizer PLZ oder einen Ortsnamen eingeben.");
      $input.trigger("focus");
      return false;
    }

    if (/^\d+$/.test(searchText) && !/^\d{4}$/.test(searchText)) {
      $feedback.addClass("is-error").text("Bitte eine gültige vierstellige Schweizer PLZ eingeben.");
      $input.trigger("focus");
      return false;
    }

    return true;
  }

  function searchDashboardLocation() {
    const $input = $("#dashboard-location");
    const $button = $("#btn-dashboard-location");
    const $feedback = $("#dashboard-location-feedback");
    const searchText = $input.val().trim();

    $feedback.removeClass("is-error").empty();
    if (!locationInputIsValid(searchText, $input, $feedback)) {
      return;
    }

    beginRequest($button, "Standort wird gesucht …");
    $feedback.text(`„${searchText}“ wird gesucht …`);

    geocodeLocation(searchText)
      .done(function (location) {
        let pendingRequests = 2;
        const finishRequest = function () {
          pendingRequests -= 1;
          if (pendingRequests === 0) {
            endRequest($button);
            $feedback.text(`Wetter, Ladestationen und Karte wurden für ${location.name} aktualisiert.`);
          }
        };

        $("#weather-location, #charging-location, #map-place").val(searchText);
        $("#dashboard").attr("data-ort", location.name);
        $("#dashboard-footer-location").text(`Live-Daten aus offenen APIs. Standortbezug: ${location.name}.`);
        showLocationOnMap(location);

        requestWeather(location, $button, false).always(finishRequest);
        loadChargingData()
          .done(function (stations) {
            renderChargingStations(nearestStations(stations, location), location.name);
          })
          .fail(function (xhr) {
            showError($("#charging-result"), requestErrorMessage(xhr));
          })
          .always(finishRequest);
      })
      .fail(function (xhr) {
        const message = xhr && xhr.status === 404
          ? `Zur Eingabe „${searchText}“ wurde kein Schweizer Ort gefunden.`
          : requestErrorMessage(xhr);
        $feedback.addClass("is-error").text(message);
        endRequest($button);
      });
  }

  function searchWeather() {
    const searchText = $("#weather-location").val().trim();
    const $button = $("#btn-weather-search");
    const $result = $("#weather-result");

    if (!searchText) {
      showError($result, "Bitte eine Schweizer PLZ oder einen Ortsnamen eingeben.");
      $("#weather-location").trigger("focus");
      return;
    }

    if (/^\d+$/.test(searchText) && !/^\d{4}$/.test(searchText)) {
      showError($result, "Bitte eine gültige vierstellige Schweizer PLZ eingeben.");
      $("#weather-location").trigger("focus");
      return;
    }

    beginRequest($button, "Ort wird gesucht …");
    showLoading($result, `Der Wetterstandort „${searchText}“ wird gesucht …`);

    geocodeLocation(searchText)
      .done(function (location) {
        requestWeather(location, $button);
      })
      .fail(function (xhr) {
        if (xhr && xhr.status === 404) {
          showError($result, `Zur Eingabe „${searchText}“ wurde kein Schweizer Ort gefunden.`);
        } else if (xhr && xhr.status === 422) {
          showError($result, "Für den gefundenen Ort sind keine Koordinaten verfügbar.");
        } else {
          showError($result, requestErrorMessage(xhr));
        }
        endRequest($button);
      });
  }

  function ensureHighcharts() {
    if (typeof window.Highcharts !== "undefined") {
      return $.Deferred().resolve(window.Highcharts).promise();
    }

    if (!highchartsLoadPromise) {
      highchartsLoadPromise = $.getScript(API.highchartsFallback);
      highchartsLoadPromise.fail(function () {
        // Bei einem späteren Klick soll ein erneuter Ladeversuch möglich sein.
        highchartsLoadPromise = null;
      });
    }

    return highchartsLoadPromise;
  }

  function showHighchartsError() {
    $("#weather-chart").replaceWith(
      $("<p>", {
        class: "result-message result-error",
        text: "Das Wetter wurde geladen, aber das Diagramm-Modul ist momentan nicht erreichbar. Bitte erneut versuchen."
      })
    );
  }

  function renderWeatherSummary($result, data, locationName) {
    const date = new Intl.DateTimeFormat("de-CH", {
      weekday: "long",
      day: "2-digit",
      month: "2-digit"
    }).format(new Date(`${data.daily.time[0]}T12:00:00`));

    const maxTemperature = data.daily.temperature_2m_max[0];
    const minTemperature = data.daily.temperature_2m_min[0];
    const precipitation = data.daily.precipitation_sum[0];

    const $summary = $("<div>", { class: "weather-summary" }).append(
      $("<p>", {
        class: "fw-bold text-center mb-2",
        text: `${locationName} – ${date}`
      }),
      $("<div>", { class: "row g-2" }).append(
        $("<div>", { class: "col-4" }).append(
          $("<div>", { class: "weather-value" }).append(
            $("<small>", { class: "d-block", text: "Maximum" }),
            $("<strong>", { text: `${maxTemperature} °C` })
          )
        ),
        $("<div>", { class: "col-4" }).append(
          $("<div>", { class: "weather-value" }).append(
            $("<small>", { class: "d-block", text: "Minimum" }),
            $("<strong>", { text: `${minTemperature} °C` })
          )
        ),
        $("<div>", { class: "col-4" }).append(
          $("<div>", { class: "weather-value" }).append(
            $("<small>", { class: "d-block", text: "Niederschlag" }),
            $("<strong>", { text: `${precipitation} mm` })
          )
        )
      )
    );

    $result.empty().append(
      $summary,
      $("<div>", { id: "weather-chart" }),
      dataMeta("Quelle: Open-Meteo")
    );
  }

  function renderWeatherChart(data) {
    if (typeof window.Highcharts === "undefined") {
      showHighchartsError();
      return;
    }

    const temperatures = data.hourly.time.map(function (time, index) {
      return [new Date(time).getTime(), data.hourly.temperature_2m[index]];
    });

    const precipitation = data.hourly.time.map(function (time, index) {
      return [new Date(time).getTime(), data.hourly.precipitation[index]];
    });

    const rootStyles = window.getComputedStyle(document.documentElement);
    const temperatureColor = rootStyles.getPropertyValue("--chart-temperature").trim() || "#d94801";
    const precipitationColor = rootStyles.getPropertyValue("--chart-precipitation").trim() || "#0670bd";

    window.Highcharts.chart("weather-chart", {
      chart: {
        backgroundColor: "transparent",
        zooming: { type: "x" }
      },
      title: { text: "5-Tage-Prognose" },
      subtitle: { text: "Stündliche Werte – Bereich zum Zoomen ziehen" },
      xAxis: { type: "datetime" },
      yAxis: [
        {
          title: { text: "Temperatur (°C)" },
          labels: { format: "{value}°" }
        },
        {
          title: { text: "Niederschlag (mm)" },
          labels: { format: "{value} mm" },
          opposite: true,
          min: 0
        }
      ],
      tooltip: {
        shared: true,
        xDateFormat: "%A, %d.%m. %H:%M"
      },
      series: [
        {
          type: "spline",
          name: "Temperatur",
          data: temperatures,
          color: temperatureColor,
          zIndex: 2,
          tooltip: { valueSuffix: " °C" }
        },
        {
          type: "column",
          name: "Niederschlag",
          data: precipitation,
          yAxis: 1,
          color: precipitationColor,
          zIndex: 1,
          tooltip: { valueSuffix: " mm" }
        }
      ],
      credits: { enabled: false },
      accessibility: { enabled: true }
    });
  }

  function parseChargingPayload(payload) {
    let parsed = payload;

    // Die Bundesdatei wird derzeit als JSON-String ausgeliefert. Die Schleife
    // unterstützt sowohl diesen Zustand als auch ein später direktes JSON-Objekt.
    while (typeof parsed === "string") {
      parsed = JSON.parse(parsed);
    }

    const operatorGroups = parsed.EVSEData || parsed.evseData || [];
    const records = operatorGroups.flatMap(function (group) {
      return group.EVSEDataRecord || group.evseDataRecord || [];
    });

    return groupChargingPoints(records);
  }

  function groupChargingPoints(records) {
    const grouped = new Map();

    records.forEach(function (record) {
      const coordinateText = record.GeoCoordinates && record.GeoCoordinates.Google;
      if (typeof coordinateText !== "string") {
        return;
      }

      const coordinates = coordinateText.trim().split(/\s+/).map(Number);
      const lat = coordinates[0];
      const lon = coordinates[1];
      if (!Number.isFinite(lat) || !Number.isFinite(lon)) {
        return;
      }

      const address = record.Address || {};
      const key = `${lat.toFixed(5)}|${lon.toFixed(5)}`;
      const names = Array.isArray(record.ChargingStationNames) ? record.ChargingStationNames : [];
      const germanName = names.find(function (entry) {
        return entry.lang === "de";
      });
      const name = (germanName || names[0] || {}).value || address.Street || "Ladestation";

      if (!grouped.has(key)) {
        grouped.set(key, {
          key: key,
          lat: lat,
          lon: lon,
          name: name,
          street: address.Street || "Adresse nicht angegeben",
          postcode: address.PostalCode || "",
          city: address.City || "",
          plugs: new Set(),
          power: [],
          chargingPoints: 0
        });
      }

      const station = grouped.get(key);
      station.chargingPoints += 1;

      (record.Plugs || []).forEach(function (plug) {
        station.plugs.add(plug);
      });

      (record.ChargingFacilities || []).forEach(function (facility) {
        const power = Number.parseFloat(facility.power);
        if (Number.isFinite(power)) {
          station.power.push(power);
        }
      });
    });

    return Array.from(grouped.values()).map(function (station) {
      station.plugs = Array.from(station.plugs);
      station.maxPower = station.power.length ? Math.max.apply(null, station.power) : null;
      delete station.power;
      return station;
    });
  }

  function loadChargingData() {
    if (!chargingStationsPromise) {
      chargingStationsPromise = $.ajax({
        url: API.charging,
        dataType: "json",
        cache: true
      }).then(parseChargingPayload);

      chargingStationsPromise.fail(function () {
        chargingStationsPromise = null;
      });
    }

    return chargingStationsPromise;
  }

  function distanceInKilometres(lat1, lon1, lat2, lon2) {
    const earthRadius = 6371;
    const toRadians = function (degrees) {
      return degrees * Math.PI / 180;
    };
    const latDifference = toRadians(lat2 - lat1);
    const lonDifference = toRadians(lon2 - lon1);
    const a = Math.sin(latDifference / 2) ** 2
      + Math.cos(toRadians(lat1)) * Math.cos(toRadians(lat2))
      * Math.sin(lonDifference / 2) ** 2;

    return earthRadius * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
  }

  function nearestStations(stations, origin) {
    return stations
      .map(function (station) {
        return Object.assign({}, station, {
          distance: distanceInKilometres(origin.lat, origin.lon, station.lat, station.lon)
        });
      })
      .sort(function (a, b) {
        return a.distance - b.distance;
      })
      .slice(0, 5);
  }

  function renderChargingStations(stations, originLabel, updateHeading = true) {
    const $result = $("#charging-result");
    currentStations = stations;
    if (updateHeading) {
      $("#charging-title").text(`Die 5 nächsten Ladestationen in ${originLabel}`);
    }

    const $list = $("<div>", {
      class: "charging-list",
      role: "list",
      "aria-label": `Nächste Ladestationen in ${originLabel}`
    });

    stations.forEach(function (station, index) {
      const details = [
        `${station.street}, ${station.postcode} ${station.city}`.trim(),
        `${station.distance.toFixed(2)} km entfernt`,
        `${station.chargingPoints} Ladepunkt${station.chargingPoints === 1 ? "" : "e"}`,
        station.maxPower ? `bis ${station.maxPower} kW` : null
      ].filter(Boolean).join(" · ");

      const $station = $("<button>", {
        type: "button",
        class: "charging-station",
        role: "listitem",
        "data-station-key": station.key,
        "aria-label": `${station.name}, ${details}. Auf Karte zeigen.`
      }).append(
        $("<span>", {
          class: "charging-station-name",
          text: `${index + 1}. ${station.name}`
        }),
        $("<span>", {
          class: "charging-station-details",
          text: details
        })
      );

      $station.data("station", station);
      $list.append($station);
    });

    $list.on("click", ".charging-station", function () {
      focusStation($(this).data("station"));
    });

    $result.empty().append(
      $("<p>", {
        class: "small fw-semibold text-center mb-1",
        text: `Die 5 nächsten Ladestationen in ${originLabel}`
      }),
      $list,
      dataMeta("Quelle: Bundesamt für Energie")
    );

    updateStationMarkers();
  }

  function loadChargingForLenzburg() {
    const $button = $("#btn-charging");
    const $result = $("#charging-result");

    beginRequest($button, "Datei wird geladen …");
    showLoading($result, "Die schweizweite Ladestationsdatei wird geladen und ausgewertet …");

    loadChargingData()
      .done(function (stations) {
        renderChargingStations(nearestStations(stations, LENZBURG), "Lenzburg", false);
      })
      .fail(function (xhr) {
        showError($result, requestErrorMessage(xhr));
      })
      .always(function () {
        endRequest($button);
      });
  }

  function searchChargingByLocation() {
    const searchText = $("#charging-location").val().trim();
    const $button = $("#btn-charging-location");
    const $result = $("#charging-result");

    if (!searchText) {
      showError($result, "Bitte eine Schweizer PLZ oder einen Ortsnamen eingeben.");
      $("#charging-location").trigger("focus");
      return;
    }

    if (/^\d+$/.test(searchText) && !/^\d{4}$/.test(searchText)) {
      showError($result, "Bitte eine gültige vierstellige Schweizer PLZ eingeben.");
      $("#charging-location").trigger("focus");
      return;
    }

    beginRequest($button, "Suche …");
    showLoading($result, `Standort und Ladestationen für „${searchText}“ werden gesucht …`);

    $.when(geocodeLocation(searchText), loadChargingData())
      .done(function (origin, stations) {
        renderChargingStations(nearestStations(stations, origin), origin.name);
      })
      .fail(function (xhr) {
        if (xhr && xhr.status === 404) {
          showError($result, `Zur Eingabe „${searchText}“ wurde kein Schweizer Ort gefunden.`);
          return;
        }
        showError($result, requestErrorMessage(xhr));
      })
      .always(function () {
        endRequest($button);
      });
  }

  function ensureMap() {
    if (map) {
      return true;
    }

    if (typeof L === "undefined") {
      showError($("#map-result"), "Leaflet konnte nicht geladen werden.");
      return false;
    }

    $("#map-result").empty().append($("<div>", {
      id: "map",
      role: "application",
      "aria-label": "Interaktive Karte"
    }));

    map = L.map("map").setView([LENZBURG.lat, LENZBURG.lon], LENZBURG.zoom);

    L.tileLayer(
      "https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.pixelkarte-farbe/default/current/3857/{z}/{x}/{y}.jpeg",
      {
        maxZoom: 18,
        attribution: "&copy; swisstopo"
      }
    ).addTo(map);

    stationLayer = L.layerGroup().addTo(map);
    placeMarker = L.marker([LENZBURG.lat, LENZBURG.lon])
      .addTo(map)
      .bindPopup("Lenzburg, Schweiz");

    updateStationMarkers();
    window.setTimeout(function () {
      map.invalidateSize();
    }, 0);

    return true;
  }

  function loadMap() {
    showLocationOnMap(LENZBURG);
  }

  function showLocationOnMap(location) {
    if (!ensureMap()) {
      return false;
    }

    map.setView([location.lat, location.lon], location.zoom || 14);
    placeMarker
      .setLatLng([location.lat, location.lon])
      .bindPopup(location.name)
      .openPopup();
    return true;
  }

  function stripHtml(value) {
    return $("<div>").html(value || "").text();
  }

  function searchPlace() {
    const searchText = $("#map-place").val().trim();
    const $button = $("#btn-map-place");

    if (!searchText) {
      showError($("#map-result"), "Bitte zuerst einen Ortsnamen eingeben.");
      $("#map-place").trigger("focus");
      return;
    }

    beginRequest($button, "Suche …");

    geocodeLocation(searchText)
      .done(function (location) {
        showLocationOnMap(location);
      })
      .fail(function (xhr) {
        const message = xhr && xhr.status === 404
          ? `Der Ort „${searchText}“ wurde nicht gefunden.`
          : requestErrorMessage(xhr);
        window.alert(message);
      })
      .always(function () {
        endRequest($button);
      });
  }

  function popupContentForStation(station) {
    const container = document.createElement("div");
    const title = document.createElement("strong");
    const address = document.createElement("div");
    const distance = document.createElement("div");

    title.textContent = station.name;
    address.textContent = `${station.street}, ${station.postcode} ${station.city}`.trim();
    distance.textContent = Number.isFinite(station.distance)
      ? `${station.distance.toFixed(2)} km vom Suchpunkt entfernt`
      : "Ladestation";

    container.append(title, address, distance);
    return container;
  }

  function updateStationMarkers() {
    if (!map || !stationLayer) {
      return;
    }

    stationLayer.clearLayers();
    stationMarkers = new Map();

    currentStations.forEach(function (station) {
      const marker = L.marker([station.lat, station.lon])
        .bindPopup(popupContentForStation(station))
        .addTo(stationLayer);
      marker.on("click", function () {
        highlightStationInList(station, true);
      });
      stationMarkers.set(station.key, marker);
    });
  }

  function highlightStationInList(station, scrollIntoView = false) {
    const $stations = $(".charging-station");
    const $selected = $stations.filter(function () {
      return $(this).attr("data-station-key") === station.key;
    });

    $stations.removeClass("is-active").attr("aria-current", null);
    $selected.addClass("is-active").attr("aria-current", "true");

    if (scrollIntoView && $selected.length) {
      $selected[0].scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }

  function focusStation(station) {
    if (!ensureMap()) {
      return;
    }

    updateStationMarkers();
    highlightStationInList(station);
    map.setView([station.lat, station.lon], 17);

    const marker = stationMarkers.get(station.key);
    if (marker) {
      marker.openPopup();
    }

    document.querySelector("#map-result").scrollIntoView({
      behavior: "smooth",
      block: "center"
    });
  }

  function formatRaceRoomNumber(value, maximumFractionDigits) {
    const number = Number(value);
    if (!Number.isFinite(number)) {
      return "–";
    }

    return new Intl.NumberFormat("de-CH", {
      minimumFractionDigits: 0,
      maximumFractionDigits: maximumFractionDigits
    }).format(number);
  }

  function renderRaceRoomLeaderboard(payload) {
    const $result = $("#leaderboard-result");
    const drivers = payload && Array.isArray(payload.results) ? payload.results.slice(0, 10) : [];

    if (!drivers.length) {
      showError($result, "RaceRoom hat momentan keine Ranglisteneinträge zurückgegeben.");
      return;
    }

    const $table = $("<table>", {
      class: "table table-hover align-middle leaderboard-table mb-0"
    });
    const $head = $("<thead>").append(
      $("<tr>").append(
        $("<th>", { scope: "col", text: "World" }),
        $("<th>", { scope: "col", text: "Driver" }),
        $("<th>", { scope: "col", class: "text-end", text: "Rating" }),
        $("<th>", { scope: "col", class: "text-end", text: "Reputation" }),
        $("<th>", { scope: "col", class: "text-end", text: "Races" })
      )
    );
    const $body = $("<tbody>");

    drivers.forEach(function (driver) {
      const profileUrl = `https://game.raceroomracing.com/users/${encodeURIComponent(driver.userName)}`;
      const countryCode = String(driver.countryCode || "").toLowerCase();
      const $driverLink = $("<a>", {
        class: "leaderboard-driver-link",
        href: profileUrl,
        target: "_blank",
        rel: "noopener noreferrer"
      });

      if (countryCode) {
        $driverLink.append(
          $("<img>", {
            class: "leaderboard-flag",
            src: `https://game.raceroomracing.com/assets/flag-${countryCode}.svg`,
            alt: driver.countryName || countryCode.toUpperCase(),
            title: driver.countryName || countryCode.toUpperCase()
          })
        );
      }

      $driverLink.append(
        $("<span>", { class: "leaderboard-driver-name", text: driver.displayName || driver.userName }),
        $("<span>", { class: "leaderboard-team", text: driver.team || "Privateer" })
      );

      $body.append(
        $("<tr>").append(
          $("<th>", { scope: "row", class: "leaderboard-position", text: driver.position }),
          $("<td>").append($driverLink),
          $("<td>", { class: "text-end fw-semibold", "data-label": "Rating", text: formatRaceRoomNumber(driver.rating, 0) }),
          $("<td>", { class: "text-end", "data-label": "Reputation", text: formatRaceRoomNumber(driver.reputation, 1) }),
          $("<td>", { class: "text-end", "data-label": "Races", text: formatRaceRoomNumber(driver.racesCompleted, 0) })
        )
      );
    });

    const updatedAt = payload.updatedAt
      ? new Intl.DateTimeFormat("de-CH", { dateStyle: "short", timeStyle: "medium" }).format(new Date(payload.updatedAt))
      : "soeben";

    $table.append($head, $body);
    $result.empty().append(
      $("<div>", { class: "table-responsive leaderboard-table-wrap" }).append($table),
      $("<p>", {
        class: "leaderboard-updated mb-0",
        text: `Live von RaceRoom · aktualisiert ${updatedAt}`
      })
    );
  }

  function parseRaceRoomMarkdown(markdown) {
    const drivers = [];
    const entryPattern = /\[(\d+)\s+!\[Image\s+\d+:\s*([^\]]+)\]\(([^)]+)\)\s+\*\*([^*]+)\*\*\s*(.*?)\s*([\d,]+)\s+([\d.]+)\s+([\d,]+)\]\((https?:\/\/[^)]+\/users\/[^)]+)\)/g;
    let match;

    while ((match = entryPattern.exec(markdown)) !== null && drivers.length < 10) {
      const flagMatch = match[3].match(/flag-([a-z]{2})\.svg/i);
      const profileUrl = new URL(match[9]);
      const userName = decodeURIComponent(profileUrl.pathname.split("/").filter(Boolean).pop() || "");

      drivers.push({
        position: Number(match[1]),
        userName: userName,
        displayName: match[4].trim(),
        team: match[5].trim(),
        rating: Number(match[6].replaceAll(",", "")),
        reputation: Number(match[7]),
        racesCompleted: Number(match[8].replaceAll(",", "")),
        countryCode: flagMatch ? flagMatch[1].toUpperCase() : "",
        countryName: match[2].trim()
      });
    }

    if (drivers.length < 10) {
      return $.Deferred().reject({
        status: 502,
        responseText: "Die RaceRoom-Rangliste konnte nicht vollständig gelesen werden."
      }).promise();
    }

    return {
      results: drivers,
      updatedAt: new Date().toISOString(),
      source: "https://game.raceroomracing.com/multiplayer-rankings"
    };
  }

  function requestRaceRoomLeaderboard() {
    return $.ajax({
      url: API.raceRoomLeaderboard,
      dataType: "json",
      cache: false
    }).then(
      function (payload) {
        return payload;
      },
      function () {
        // Ein normaler Static-Server kennt den lokalen Proxy nicht. In diesem
        // Fall liest der Browser-Fallback dieselbe öffentliche RaceRoom-Seite.
        return $.ajax({
          url: API.raceRoomReader,
          dataType: "text",
          cache: false
        }).then(parseRaceRoomMarkdown);
      }
    );
  }

  function loadRaceRoomLeaderboard() {
    const $button = $("#btn-leaderboard");
    const $result = $("#leaderboard-result");

    beginRequest($button, "Rangliste wird geladen …");
    showLoading($result, "Die aktuelle RaceRoom-Multiplayer-Rangliste wird geladen …");

    requestRaceRoomLeaderboard()
      .done(renderRaceRoomLeaderboard)
      .fail(function (xhr) {
        showError($result, requestErrorMessage(xhr));
      })
      .always(function () {
        endRequest($button);
      });
  }

  function buildRedditQuery() {
    const topicQueries = [];
    $(".reddit-topic:checked").each(function () {
      const query = String($(this).data("query") || "").trim();
      if (query) {
        topicQueries.push(`(${query})`);
      }
    });

    const customQuery = $("#reddit-query").val().trim();
    const topics = topicQueries.length ? `(${topicQueries.join(" OR ")})` : "";

    if (customQuery && topics) {
      return `(${customQuery}) AND ${topics}`;
    }
    return customQuery || topics;
  }

  function redditTopicLabels(post) {
    const searchableText = `${post.title || ""} ${post.excerpt || ""}`;
    const labels = [];
    if (/\bdlp\b|data loss prevention/i.test(searchableText)) {
      labels.push("DLP");
    }
    if (/awareness/i.test(searchableText)) {
      labels.push("Awareness");
    }
    if (/governance/i.test(searchableText)) {
      labels.push("Governance");
    }
    return labels;
  }

  function renderRedditResults() {
    const $result = $("#reddit-result");
    if (!redditResults.length) {
      $result.empty().append(
        $("p", {
          class: "result-message mb-0",
          text: "Reddit hat zu dieser Suche keine Beiträge zurückgegeben."
        })
      );
      return;
    }

    const pageCount = Math.ceil(redditResults.length / REDDIT_PAGE_SIZE);
    redditPage = Math.min(Math.max(redditPage, 1), pageCount);
    const start = (redditPage - 1) * REDDIT_PAGE_SIZE;
    const pageItems = redditResults.slice(start, start + REDDIT_PAGE_SIZE);
    const $list = $("<div>", { class: "reddit-list" });

    pageItems.forEach(function (post) {
      const publishedAt = Number(post.createdUtc)
        ? new Intl.DateTimeFormat("de-CH", { dateStyle: "medium" }).format(new Date(Number(post.createdUtc) * 1000))
        : "Datum unbekannt";
      const labels = redditTopicLabels(post);
      const $article = $("<article>", { class: "reddit-post" }).append(
        $("<a>", {
          class: "reddit-post-title",
          href: post.permalink,
          target: "_blank",
          rel: "noopener noreferrer",
          text: post.title
        }),
        $("<p>", {
          class: "reddit-post-meta",
          text: `${post.subreddit} · u/${post.author} · ${publishedAt} · ${formatRaceRoomNumber(post.score, 0)} Punkte · ${formatRaceRoomNumber(post.comments, 0)} Kommentare`
        })
      );

      if (post.excerpt) {
        $article.append($("<p>", { class: "reddit-post-excerpt", text: post.excerpt }));
      }

      if (labels.length) {
        const $badges = $("<div>", { class: "reddit-topic-badges", "aria-label": "Erkannte Themen" });
        labels.forEach(function (label) {
          $badges.append($("<span>", { class: "reddit-topic-badge", text: label }));
        });
        $article.append($badges);
      }
      $list.append($article);
    });

    const firstVisible = start + 1;
    const lastVisible = Math.min(start + REDDIT_PAGE_SIZE, redditResults.length);
    const $pagination = $("<div>", { class: "reddit-pagination" }).append(
      $("<button>", {
        type: "button",
        class: "btn btn-outline-primary btn-sm",
        text: "Zurück",
        disabled: redditPage === 1
      }).on("click", function () {
        redditPage -= 1;
        renderRedditResults();
      }),
      $("<span>", {
        class: "reddit-results-meta",
        text: `Beiträge ${firstVisible}–${lastVisible} von ${redditResults.length} · Seite ${redditPage} von ${pageCount}`
      }),
      $("<button>", {
        type: "button",
        class: "btn btn-outline-primary btn-sm",
        text: "Weiter",
        disabled: redditPage === pageCount
      }).on("click", function () {
        redditPage += 1;
        renderRedditResults();
      })
    );

    $result.empty().append($list, $pagination, dataMeta("Quelle: Reddit"));
  }

  function loadRedditSearch() {
    const query = buildRedditQuery();
    const $button = $("#btn-reddit-search");
    const $result = $("#reddit-result");

    if (!query) {
      showError($result, "Bitte mindestens einen Themenfilter auswählen oder einen Suchbegriff eingeben.");
      $("#reddit-query").trigger("focus");
      return;
    }

    beginRequest($button, "Reddit wird durchsucht …");
    showLoading($result, "Die relevantesten öffentlichen Reddit-Beiträge werden gesucht …");

    $.ajax({
      url: API.redditSearch,
      dataType: "json",
      cache: false,
      data: { q: query }
    })
      .done(function (payload) {
        redditResults = payload && Array.isArray(payload.results) ? payload.results : [];
        redditPage = 1;
        renderRedditResults();
      })
      .fail(function (xhr) {
        const message = xhr && xhr.responseJSON && xhr.responseJSON.error
          ? xhr.responseJSON.error
          : requestErrorMessage(xhr);
        showError($result, message);
      })
      .always(function () {
        endRequest($button);
      });
  }

  $("#btn-dashboard-location").on("click", searchDashboardLocation);
  $("#btn-cat").on("click", loadCat);
  $("#btn-brainrot").on("click", loadBrainrotMeme);
  $("#btn-meme-search").on("click", loadGeneralMeme);
  $("#btn-bitcoin").on("click", loadBitcoinPrice);
  $("#btn-weather").on("click", loadWeather);
  $("#btn-weather-search").on("click", searchWeather);
  $("#btn-charging").on("click", loadChargingForLenzburg);
  $("#btn-charging-location").on("click", searchChargingByLocation);
  $("#btn-map").on("click", loadMap);
  $("#btn-map-place").on("click", searchPlace);
  $("#btn-leaderboard").on("click", loadRaceRoomLeaderboard);
  $("#btn-reddit-search").on("click", loadRedditSearch);

  $("#dashboard-location").on("keydown", function (event) {
    if (event.key === "Enter") {
      searchDashboardLocation();
    }
  });

  $("#meme-search-query").on("keydown", function (event) {
    if (event.key === "Enter") {
      loadGeneralMeme();
    }
  });

  $("#charging-location").on("keydown", function (event) {
    if (event.key === "Enter") {
      searchChargingByLocation();
    }
  });

  $("#weather-location").on("keydown", function (event) {
    if (event.key === "Enter") {
      searchWeather();
    }
  });

  $("#map-place").on("keydown", function (event) {
    if (event.key === "Enter") {
      searchPlace();
    }
  });

  $("#reddit-query").on("keydown", function (event) {
    if (event.key === "Enter") {
      loadRedditSearch();
    }
  });

  function loadInitialDashboard() {
    loadCat();
    loadBrainrotMeme();
    loadGeneralMeme();
    loadBitcoinPrice();
    loadWeather();
    loadChargingForLenzburg();
    loadMap();
    loadRaceRoomLeaderboard();
    loadRedditSearch();
  }

  function enableScrollMorph() {
    const cards = Array.from(document.querySelectorAll(".feature-card"));
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    if (reduceMotion) {
      return;
    }

    const viewportCutoff = window.innerHeight * 0.92;
    const hiddenCards = cards.filter(function (card) {
      return card.getBoundingClientRect().top > viewportCutoff;
    });

    hiddenCards.forEach(function (card, index) {
      card.classList.add("scroll-morph-pending");
      card.style.setProperty("--morph-delay", `${(index % 2) * 90}ms`);
    });

    let scrollFramePending = false;
    let lastScrollY = window.scrollY;
    let scrollDirection = "down";

    function updateMorphCards() {
      hiddenCards.forEach(function (card) {
        const bounds = card.getBoundingClientRect();

        if (scrollDirection === "down" && bounds.top < window.innerHeight * 0.9 && bounds.bottom > 0) {
          card.classList.add("is-visible");
        }

        if (scrollDirection === "up" && bounds.top > window.innerHeight * 0.78) {
          card.classList.remove("is-visible");
        }
      });
    }

    function onScroll() {
      const currentScrollY = window.scrollY;
      if (Math.abs(currentScrollY - lastScrollY) > 2) {
        scrollDirection = currentScrollY > lastScrollY ? "down" : "up";
      }
      lastScrollY = currentScrollY;

      if (scrollFramePending) {
        return;
      }

      scrollFramePending = true;
      window.requestAnimationFrame(function () {
        updateMorphCards();
        scrollFramePending = false;
      });
    }

    window.addEventListener("scroll", onScroll, { passive: true });
  }

  enableScrollMorph();
  loadInitialDashboard();
});
