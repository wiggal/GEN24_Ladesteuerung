<?php
// Wetterverlauf am Anlagenstandort: Daten von Open-Meteo
// Benötigt PHP 7.4 oder neuer: sudo apt install php-cli php-sqlite3
// Erstimport am Stück (optional): php 10_tab_wetterdaten.php
// Koordinaten aus ../CONFIG/weather.ini bzw. weather_priv.ini, Sektion [pv.strings]
// Als Tab wird die Datei in index.php eingebunden, Abruf und Löschen rufen sie direkt auf
$eingebettet = realpath($_SERVER['SCRIPT_FILENAME'] ?? '') !== __FILE__;
chdir(__DIR__); // config_parser.php lädt config.ini relativ zum Arbeitsverzeichnis
require_once 'config_parser.php';
merge_config_into_globals('../CONFIG/weather.ini');
define('LAT', (float) $GLOBALS['pv.strings']['lat']);
define('LON', (float) $GLOBALS['pv.strings']['lon']);
define('ORT', LAT . '° N, ' . LON . '° O');
const START = '2015-01-01';
const VERGLEICH_VON = 1991; // Jahre für das Mittel in der Statistik
const VERGLEICH_BIS = 2020;
const OM_ARCHIV = 'https://archive-api.open-meteo.com/v1/archive?';
const OM_VORHERSAGE = 'https://api.open-meteo.com/v1/forecast?';
const FELDER = [ // Spalte => Open-Meteo-Feld
    'luft' => 'temperature_2m', 'feuchte' => 'relative_humidity_2m', 'regen' => 'precipitation', 'druck' => 'pressure_msl',
    'wind' => 'wind_speed_10m', 'boe' => 'wind_gusts_10m', 'richtung' => 'wind_direction_10m', 'sonne' => 'sunshine_duration',
];
date_default_timezone_set('Europe/Berlin');
$cli = PHP_SAPI === 'cli';

$db = new SQLite3(__DIR__ . '/wetterdate_openmeteo.sqlite');
$db->enableExceptions(true);
$db->busyTimeout(30000);
// Spalte roh: der vollständige Datensatz als JSON, damit nichts verloren geht
$db->exec('CREATE TABLE IF NOT EXISTS messungen (zeit INTEGER PRIMARY KEY, prognose INTEGER, station TEXT, ' . implode(' REAL, ', array_keys(FELDER)) . ' REAL, roh TEXT)');
// Mittel der Vergleichsjahre je Kalendertag (MM-TT)
$db->exec('CREATE TABLE IF NOT EXISTS referenz (tag TEXT PRIMARY KEY, tmittel REAL, regen REAL, sonne REAL)');
$db->exec('CREATE TABLE IF NOT EXISTS stand (name TEXT PRIMARY KEY, wert INTEGER)');

$db->exec('CREATE TABLE IF NOT EXISTS cache (name TEXT PRIMARY KEY, bis INTEGER, wert TEXT)');

// Führt ein vorbereitetes Statement mit den Parametern aus (auch mehrfach verwendbar)
function ausfuehren(SQLite3Stmt $stmt, array $parameter = []): SQLite3Result
{
    $stmt->reset();
    foreach (array_values($parameter) as $i => $wert) $stmt->bindValue($i + 1, $wert); // Typ folgt aus dem PHP-Typ
    return $stmt->execute();
}

// Liefert alle Zeilen einer Abfrage als assoziative Arrays
function alle(SQLite3 $db, string $sql): array
{
    $ergebnis = $db->query($sql);
    $zeilen = [];
    while ($zeile = $ergebnis->fetchArray(SQLITE3_ASSOC)) $zeilen[] = $zeile;
    $ergebnis->finalize();
    return $zeilen;
}

// Liefert einen berechneten Wert aus dem Cache oder berechnet und speichert ihn
function cache(SQLite3 $db, string $name, int $bis, callable $berechne)
{
    $q = $db->prepare('SELECT wert FROM cache WHERE name = ?');
    $ergebnis = ausfuehren($q, [$name]);
    $zeile = $ergebnis->fetchArray(SQLITE3_NUM);
    $wert = $zeile === false ? false : $zeile[0];
    $q->close(); // Lesesperre sofort freigeben
    if ($wert !== false) return unserialize($wert, ['allowed_classes' => false]);
    $neu = $berechne();
    ausfuehren($db->prepare('REPLACE INTO cache VALUES (?, ?, ?)'), [$name, $bis, serialize($neu)]);
    return $neu;
}

function hole_json(string $url): ?array
{
    $antwort = @file_get_contents($url, false, stream_context_create(['http' => ['timeout' => 60]]));
    return $antwort === false ? null : json_decode($antwort, true);
}

// Liefert das Ende des Blocks und Zeilen [zeit, prognose, station, Werte je Spalte, roh]
// Archiv für ältere Tage, Vorhersage-API für die letzten 10 Tage und die Zukunft
function hole_openmeteo(int $ab): ?array
{
    $archiv = $ab < time() - 10 * 86400;
    $ende = $archiv ? min(strtotime('+1 year', $ab), time() - 7 * 86400) : time() + 11 * 86400;
    $daten = hole_json(($archiv ? OM_ARCHIV : OM_VORHERSAGE) . http_build_query([
        'latitude' => LAT, 'longitude' => LON, 'start_date' => date('Y-m-d', $ab), 'end_date' => date('Y-m-d', $ende),
        'hourly' => implode(',', FELDER), 'timeformat' => 'unixtime', 'timezone' => 'Europe/Berlin',
    ]));
    if (!isset($daten['hourly']['time'])) return null;
    $zeilen = [];
    foreach ($daten['hourly']['time'] as $i => $zeit) {
        $w = [];
        foreach (FELDER as $spalte => $feld) $w[$spalte] = $daten['hourly'][$feld][$i] ?? null;
        if ($w['luft'] === null) continue;
        if ($w['sonne'] !== null) $w['sonne'] /= 60; // Sekunden in Minuten
        $zeilen[] = [$zeit, (int) ($zeit > time()), null, array_values($w), json_encode($w)];
    }
    return [$ende, $zeilen];
}

// Holt die Vergleichsjahre einmalig, speichert aber nur die Mittel je Kalendertag
function lade_referenz(SQLite3 $db): bool
{
    $jahre = VERGLEICH_VON * 10000 + VERGLEICH_BIS;
    if ($db->querySingle("SELECT wert FROM stand WHERE name = 'referenz'") == $jahre) return true;
    set_time_limit(120);
    $daten = hole_json(OM_ARCHIV . http_build_query([
        'latitude' => LAT, 'longitude' => LON, 'start_date' => VERGLEICH_VON . '-01-01', 'end_date' => VERGLEICH_BIS . '-12-31',
        'daily' => 'temperature_2m_mean,precipitation_sum,sunshine_duration', 'timezone' => 'Europe/Berlin',
    ]));
    if (!isset($daten['daily']['time'])) return false;
    $spalten = ['temperature_2m_mean', 'precipitation_sum', 'sunshine_duration'];
    $tage = [];
    foreach ($daten['daily']['time'] as $i => $datum) {
        foreach ($spalten as $k => $feld) {
            $wert = $daten['daily'][$feld][$i] ?? null;
            if ($wert !== null) $tage[substr($datum, 5)][$k][] = $wert;
        }
    }
    $db->exec('BEGIN');
    $db->exec('DELETE FROM referenz');
    $ein = $db->prepare('INSERT INTO referenz VALUES (?, ?, ?, ?)');
    foreach ($tage as $tag => $werte) {
        $m = array_map(fn($k) => isset($werte[$k]) ? array_sum($werte[$k]) / count($werte[$k]) : null, [0, 1, 2]);
        if ($m[2] !== null) $m[2] /= 3600; // Sekunden in Stunden
        ausfuehren($ein, [$tag, ...$m]);
    }
    ausfuehren($db->prepare('REPLACE INTO stand VALUES (?, ?)'), ['referenz', $jahre]);
    $db->exec('COMMIT');
    return true;
}

// Vergleichswerte für den Zeitraum von Monat-Tag $a bis einschließlich $b
function referenz(SQLite3 $db, string $a, string $b, bool $schaltjahr): array
{
    $q = $db->prepare('SELECT AVG(tmittel) tmittel, SUM(regen) regen, SUM(sonne) sonne FROM referenz WHERE tag BETWEEN ? AND ? AND tag <> ?');
    $zeile = ausfuehren($q, [$a, $b, $schaltjahr ? '' : '02-29'])->fetchArray(SQLITE3_ASSOC);
    $q->close();
    return array_map(fn($v) => $v === null ? null : (float) $v, $zeile);
}

// Holt nur, was seit dem letzten gespeicherten Stand fehlt, in Blöcken von höchstens einem Jahr
function synchronisiere(SQLite3 $db, bool $cli): array
{
    $stand = array_column(alle($db, 'SELECT name, wert FROM stand'), 'wert', 'name');
    $bisher = (int) ($stand['bisher'] ?? strtotime(START));
    if (time() - ($stand['geprueft'] ?? 0) < 3600) return [true, null, $bisher];
    set_time_limit($cli ? 0 : 120);
    $beginn = time();
    $merke = $db->prepare('REPLACE INTO stand VALUES (?, ?)');
    $ein = $db->prepare('REPLACE INTO messungen (zeit, prognose, station, ' . implode(', ', array_keys(FELDER)) . ', roh) VALUES (?, ?, ?' . str_repeat(', ?', count(FELDER)) . ', ?)');
    do {
        $ab = max(strtotime(START), $bisher - 2 * 86400); // 2 Tage Überlappung für Nachlieferungen
        $block = hole_openmeteo($ab);
        if ($block === null) return [false, 'Open-Meteo hat keine Daten geliefert. ' . strstr(error_get_last()['message'] ?? '', 'Failed'), $bisher];
        [$ende, $zeilen] = $block;
        $letzte = $bisher;
        $db->exec('BEGIN');
        $db->exec("DELETE FROM cache WHERE bis >= $ab");
        $db->exec("DELETE FROM messungen WHERE prognose = 1 AND zeit >= $ab AND zeit <= $ende");
        foreach ($zeilen as [$zeit, $prognose, $station, $werte, $roh]) {
            if (!$prognose) $letzte = max($letzte, $zeit);
            ausfuehren($ein, [$zeit, $prognose, $station, ...$werte, $roh]);
        }
        $aktuell = $ende >= time() - 3 * 86400;
        $bisher = $aktuell ? $letzte : $ende;
        ausfuehren($merke, ['bisher', $bisher]);
        if ($aktuell) ausfuehren($merke, ['geprueft', time()]);
        $db->exec('COMMIT');
        if ($cli) echo 'gespeichert bis ' . date('d.m.Y', $bisher) . PHP_EOL;
    } while (!$aktuell && ($cli || time() - $beginn < 20));
    return [$aktuell, null, $bisher];
}

// Wurde START vorverlegt, den Importstand zurücksetzen, damit die älteren Jahre nachgeladen werden
if ($db->querySingle('SELECT MIN(zeit) FROM messungen') > strtotime(START) + 2 * 86400) $db->exec('DELETE FROM stand');
if ($cli) exit((synchronisiere($db, true)[1] ?? 'OK') . PHP_EOL);
$tabname = $eingebettet ? $activeTab : (is_string($_POST['tab'] ?? null) ? $_POST['tab'] : '');
$zurueck = $tabname === '' ? basename(__FILE__) : 'index.php?tab=' . rawurlencode($tabname);
if (isset($_POST['db_loeschen'])) { // alle gespeicherten Wetterdaten verwerfen
    // Kennwort aus config.ini bzw. config_priv.ini, [General] passwd_configedit
    $soll = (string) ($GLOBALS['passwd_configedit'] ?? '');
    $ist = is_string($_POST['kennwort'] ?? null) ? $_POST['kennwort'] : '';
    if ($soll === '' || !hash_equals($soll, $ist)) {
        sleep(1);
        header('Location: ' . $zurueck . ($tabname === '' ? '?' : '&') . 'kennwort=falsch', true, 303);
        exit;
    }
    $db->exec('BEGIN');
    foreach (['messungen', 'stand', 'cache', 'referenz'] as $t) $db->exec("DELETE FROM $t");
    $db->exec('COMMIT');
    $db->exec('VACUUM');
    header('Location: ' . $zurueck, true, 303);
    exit;
}
if (isset($_GET['sync'])) { // Abruf im Hintergrund, Antwort als JSON
    [$fertig, $fehler, $bisher] = synchronisiere($db, false);
    header('Content-Type: application/json');
    exit(json_encode(['fertig' => $fertig, 'fehler' => $fehler, 'bisher' => date('d.m.Y', $bisher)]));
}
$abrufen = time() - (int) $db->querySingle("SELECT wert FROM stand WHERE name = 'geprueft'") >= 3600;

$text = fn(string $k) => is_string($_GET[$k] ?? null) ? $_GET[$k] : '';
$ansicht = in_array($text('ansicht'), ['woche', 'monat', 'jahr', 'vorhersage'], true) ? $text('ansicht') : 'tag';
$max = date('Y-m-d', strtotime('+11 days'));
$wunsch = $text('tag');
$tag = preg_match('/^(\d{4})-(\d\d)-(\d\d)$/', $wunsch, $m) && checkdate((int) $m[2], (int) $m[3], (int) $m[1])
    && $wunsch >= START && $wunsch <= $max ? $wunsch : date('Y-m-d');
if ($ansicht === 'vorhersage') $tag = date('Y-m-d');
$d0 = new DateTimeImmutable($tag);
$zeitraeume = [
    'woche' => [$d0->modify('monday this week'), '1 week'],
    'monat' => [$d0->modify('first day of this month'), '1 month'],
    'jahr' => [$d0->modify('first day of january this year'), '1 year'],
    'vorhersage' => [$d0, '12 days'],
    'tag' => [$d0, '1 day'],
];
[$erster, $schritt] = $zeitraeume[$ansicht];
$von = $erster->getTimestamp();
$bis = $erster->modify("+$schritt")->getTimestamp();
$monate = ['Januar', 'Februar', 'März', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober', 'November', 'Dezember'];
$titel = [
    'woche' => 'Woche ' . $erster->format('W') . ': ' . date('d.m.', $von) . ' bis ' . date('d.m.Y', $bis - 1),
    'monat' => $monate[$erster->format('n') - 1] . ' ' . $erster->format('Y'),
    'jahr' => 'Jahr ' . $erster->format('Y'),
    'vorhersage' => 'Vorhersage ab heute, ' . date('d.m.Y', $von),
    'tag' => date('d.m.Y', $von),
][$ansicht];

$zahl = fn($v) => $v === null ? '–' : number_format($v, 1, ',', '.');
// Summe: Messwert, dahinter in Klammer Messung + Vorhersage
$beide = fn(array $g, string $k, string $einheit = '') => isset($g['e_' . $k])
    ? $zahl($g['e_' . $k]) . $einheit . ' (' . $zahl($g[$k]) . $einheit . ')'
    : $zahl($g[$k]) . $einheit;
$werte = fn(array $r, string $k) => array_map('floatval', array_values(array_filter(array_column($r, $k), fn($v) => $v !== null)));
// Vorherrschende Windrichtung in Grad, nach Windgeschwindigkeit gewichtet
$richtung = function (array $r): ?int {
    $x = $y = 0.0;
    foreach ($r as $z) {
        if ($z['richtung'] === null || !$z['wind']) continue;
        $x += $z['wind'] * sin(deg2rad($z['richtung']));
        $y += $z['wind'] * cos(deg2rad($z['richtung']));
    }
    return abs($x) + abs($y) < 0.001 ? null : ((int) round(rad2deg(atan2($x, $y))) + 360) % 360;
};
$fasse = function (array $r) use ($werte, $richtung): array {
    $f = fn(string $k, callable $fn) => ($w = $werte($r, $k)) ? round($fn($w), 1) : null;
    $mittel = fn(array $w) => array_sum($w) / count($w);
    return ['tmin' => $f('luft', 'min'), 'tmittel' => $f('luft', $mittel), 'tmax' => $f('luft', 'max'),
        'regen' => $f('regen', 'array_sum'), 'sonne' => $f('sonne', fn($w) => array_sum($w) / 60),
        'feuchte' => $f('feuchte', $mittel), 'druck' => $f('druck', $mittel), 'wind' => $f('wind', $mittel), 'boe' => $f('boe', 'max'),
        'fmin' => $f('feuchte', 'min'), 'fmax' => $f('feuchte', 'max'), 'dmin' => $f('druck', 'min'), 'dmax' => $f('druck', 'max'),
        'wmin' => $f('wind', 'min'), 'wmax' => $f('wind', 'max'), 'richtung' => $richtung($r)];
};
$berechne = function () use ($db, $von, $bis, $ansicht, $monate, $fasse, $werte) {
    $rows = alle($db, "SELECT * FROM messungen WHERE zeit >= $von AND zeit < $bis ORDER BY zeit");
    if ($ansicht === 'jahr') $rows = array_values(array_filter($rows, function ($r) { return !$r['prognose']; }));
    $gesamt = $fasse($rows);
    // Sind Messung und Vorhersage gemischt, die Summen der Messwerte zusätzlich merken
    $messung = array_values(array_filter($rows, function ($r) { return !$r['prognose']; }));
    if ($messung && count($messung) < count($rows)) {
        $m = $fasse($messung);
        foreach (['regen', 'sonne'] as $k) $gesamt['e_' . $k] = $m[$k];
    }
    $punkte = [];
    $tage = [];
    if ($ansicht === 'tag') {
        foreach ($rows as $r) {
            $z = ['label' => date('H:i', (int) $r['zeit'])];
            foreach (array_keys(FELDER) as $k) $z[($r['prognose'] ? 'p_' : '') . $k] = $r[$k] === null ? null : (float) $r[$k];
            $punkte[] = $z;
        }
    } else {
        foreach ($rows as $r) $tage[date($ansicht === 'jahr' ? 'Y-m' : 'Y-m-d', (int) $r['zeit'])][] = $r;
        foreach ($tage as $t => $r) {
            $tage[$t] = $fasse($r) + ['prognose' => in_array(1, array_column($r, 'prognose')), 'stunden' => count($r)];
            $punkte[] = ['label' => $ansicht === 'jahr' ? $monate[date('n', strtotime($t)) - 1] : date('d.m.', strtotime($t))] + $tage[$t];
        }
    }
    return [count($rows) > 0, $gesamt, $punkte, $tage];
};
$gespeichert = in_array($ansicht, ['woche', 'monat', 'jahr'], true);
[$rows, $gesamt, $punkte, $tage] = $gespeichert ? cache($db, "$ansicht:v4:$von", $bis, $berechne) : $berechne();
$basis = $eingebettet ? '?tab=' . rawurlencode($tabname) . '&amp;' : '?';
$link = fn(string $a, string $t) => $basis . 'ansicht=' . $a . '&amp;tag=' . $t;

// Kennzahlen aus Messwerten (ohne Vorhersage) für die Tage von $a bis vor $b
function kennzahlen(SQLite3 $db, DateTimeImmutable $a, DateTimeImmutable $b): array
{
    return cache($db, 'k:' . $a->getTimestamp() . ':' . $b->getTimestamp(), $b->getTimestamp(), function () use ($db, $a, $b) {
        return rechne_kennzahlen($db, $a, $b);
    });
}
function rechne_kennzahlen(SQLite3 $db, DateTimeImmutable $a, DateTimeImmutable $b): array
{
    $von = $a->getTimestamp();
    $bis = $b->getTimestamp();
    $t = $regen = $sonne = [];
    foreach (alle($db, "SELECT zeit, luft, regen, sonne FROM messungen WHERE prognose = 0 AND zeit >= $von AND zeit <= $bis ORDER BY zeit") as $r) {
        if ($r['luft'] !== null && $r['zeit'] < $bis) $t[date('Y-m-d', $r['zeit'])][] = (float) $r['luft'];
        // Regen und Sonne gelten für die Stunde davor
        if ($r['zeit'] <= $von) continue;
        $tag = date('Y-m-d', $r['zeit'] - 3600);
        foreach (['regen', 'sonne'] as $k) if ($r[$k] !== null) ${$k}[$tag] = (${$k}[$tag] ?? 0) + $r[$k];
    }
    $mittel = array_map(fn($w) => array_sum($w) / count($w), $t);
    $max = array_map('max', $t);
    $min = array_map('min', $t);
    $zaehle = fn(array $w, callable $f) => $w ? count(array_filter($w, $f)) : null;
    // Zahlen nur vergleichen, wenn mindestens 90 % der Tage vorhanden sind
    $soll = 0.9 * $a->diff($b)->days;
    $k = [
        'tmittel' => $mittel ? array_sum($mittel) / count($mittel) : null,
        'tmax' => $max ? max($max) : null, 'tmaxtag' => $max ? array_search(max($max), $max) : null,
        'tmin' => $min ? min($min) : null, 'tmintag' => $min ? array_search(min($min), $min) : null,
        'sommer' => $zaehle($max, fn($v) => $v >= 25), 'heiss' => $zaehle($max, fn($v) => $v >= 30),
        'vegetation' => $zaehle($mittel, fn($v) => $v >= 5),
        'frost' => $zaehle($min, fn($v) => $v <= 0), 'eis' => $zaehle($max, fn($v) => $v <= 0),
        'regen' => $regen ? array_sum($regen) : null,
        'rmax' => $regen ? max($regen) : null, 'rmaxtag' => $regen && max($regen) > 0 ? array_search(max($regen), $regen) : null,
        'regentage' => $zaehle($regen, fn($v) => $v >= 0.1),
        'sonne' => $sonne ? array_sum($sonne) / 60 : null,
    ];
    $k['voll'] = ['tmittel' => count($t) >= $soll, 'regen' => count($regen) >= $soll, 'sonne' => count($sonne) >= $soll];
    $k['tage'] = count($t);
    return $k;
}

$st = null;
if ($ansicht === 'monat' || $ansicht === 'jahr') {
    $voll = $erster->diff($erster->modify("+$schritt"))->days;
    $ende = min($erster->modify("+$schritt"), new DateTimeImmutable('today'));
    $anzahl = $ende > $erster ? $erster->diff($ende)->days : 0;
    if ($anzahl) {
        $st = kennzahlen($db, $erster, $ende);
        $jahr = (int) $erster->format('Y');
        $seit = kennzahlen($db, $erster->setDate($jahr, 1, 1), $ende);
        // Vergleich: derselbe Zeitraum im Mittel der Vergleichsjahre
        $reihe = ['tmittel' => null, 'regen' => null, 'seit' => null, 'sonne' => null];
        if (lade_referenz($db)) {
            $letzter = $ende->modify('-1 day')->format('m-d');
            $schaltjahr = (bool) $erster->format('L');
            $reihe = referenz($db, $erster->format('m-d'), $letzter, $schaltjahr) + $reihe;
            $reihe['seit'] = referenz($db, '01-01', $letzter, $schaltjahr)['regen'];
        }
    }
}
// Zeile mit Wert, Datum, Vergleichsmittel und Abweichung
$zeile = function (string $name, $wert, string $einheit, string $datum = '', ?float $m = null, bool $prozent = false) use ($zahl) {
    $d = $m === null || $wert === null ? null : $wert - $m;
    $plus = fn($v) => ($v > 0 ? '+' : '') . $zahl($v);
    // Abweichungen fett, blau = gut, rot = schlecht: bei der Temperatur ist Minus gut, sonst Plus
    $klasse = $d === null || round($d, 1) == 0 ? 'abw' : ((round($d, 1) > 0) !== ($einheit === '°C') ? 'abw blau' : 'abw rot');
    echo '<tr><th>' . $name . '</th><td>' . (is_int($wert) ? $wert : $zahl($wert)) . '</td><td>'
        . ($datum ? date('d.m.', strtotime($datum)) : '') . '</td><td>'
        . ($m === null ? '' : $zahl($m)) . '</td><td class="' . $klasse . '">'
        . ($d === null ? '' : $plus($d)) . '</td><td class="' . $klasse . '">'
        . ($prozent && $d !== null && $m > 0 ? $plus(100 * $d / $m) . ' %' : '') . '</td></tr>';
};
?>
<?php if (!$eingebettet): ?>
<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Wetter <?= ORT ?></title>
</head>
<body>
<?php endif; ?>
<?php if ($wunsch === ''): ?><meta http-equiv="refresh" content="3600;url=<?= $basis ?>ansicht=<?= $ansicht ?>"><?php endif; ?>
<style>
.wetter { margin: 0 auto; max-width: 1100px; padding: 1rem; font-family: system-ui, sans-serif; background: #fff; color: #171c1f; }
.wetter h1 { border-bottom: 6px solid #e0a100; padding-bottom: .4rem; }
@media (max-width: 600px) { .wetter h1 { font-size: 4.8vw; white-space: nowrap; } .wetter h2 { font-size: 4.2vw; margin: .5rem 0; } }
.wetter footer { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .5rem; border-top: 1px solid #8886; margin-top: 1rem; }
.wetter footer button { margin-left: auto; }
.wetter dialog button { font: inherit; padding: .4rem .8rem; }
.wetter footer button, .wetter dialog button[name] { font: bold 1rem system-ui, sans-serif; padding: .4rem .8rem; border: 1px solid #8e1b1b; border-radius: 4px; background: #c62828; color: #fff; cursor: pointer; }
.wetter footer button:disabled { opacity: .5; cursor: default; }
.wetter nav { display: flex; flex-wrap: wrap; gap: .5rem; margin-bottom: .5rem; }
.wetter nav a, .wetter nav input, .wetter nav button { font: inherit; padding: .4rem .8rem; border: 1px solid #888; border-radius: 4px; color: inherit; text-decoration: none; }
.wetter nav a[aria-current] { background: #e0a100; color: #171c1f; }
@media (max-width: 600px) { .wetter nav { gap: .25rem; margin-bottom: .25rem; } .wetter nav a, .wetter nav input, .wetter nav button { padding: .25rem .45rem; } }
.wetter .raster { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 460px), 1fr)); gap: 1rem; }
.wetter .box { position: relative; height: 300px; min-width: 0; }
.wetter .tabelle { overflow-x: auto; margin-top: 1rem; }
.wetter table { border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums; }
.wetter th, .wetter td { padding: .3rem .6rem; border-bottom: 1px solid #8886; text-align: right; white-space: nowrap; }
.wetter .warten { display: flex; align-items: center; gap: .8rem; padding: .8rem 1rem; margin-bottom: 1rem; border: 2px solid #e0a100; border-radius: 4px; }
.wetter .kreis { flex: none; width: 1.4rem; height: 1.4rem; border: 3px solid #8886; border-top-color: #e0a100; border-radius: 50%; animation: dreh 1s linear infinite; }
.wetter .warten.aus .kreis { display: none; }
.wetter .warten[hidden] { display: none; }
.wetter #laden { position: fixed; top: 60px; left: 50%; transform: translateX(-50%); z-index: 10; margin: 0; background: #fff; box-shadow: 0 2px 10px #0004; white-space: nowrap; }
@keyframes dreh { to { transform: rotate(360deg); } }
.wetter .statistik { margin-bottom: 1.5rem; }
.wetter summary { cursor: pointer; font-weight: bold; padding: .4rem 0; }
.wetter .statistik th { text-align: left; font-weight: normal; }
.wetter .statistik .abw { font-weight: bold; }
.wetter .statistik .blau { color: #1565c0; }
.wetter .statistik .rot { color: #c62828; }
.wetter .statistik .kopf > * { font-weight: bold; border-bottom-width: 2px; }
.wetter .statistik button { font: inherit; padding: .4rem .8rem; }
@media print {
  .wetter nav, .wetter footer button, .wetter .raster, .wetter .warten, .wetter .statistik button, .wetter .statistik ~ .tabelle { display: none; }
  .wetter table { font-size: 10pt; }
}
.wetter .summe > * { font-weight: bold; border-top: 2px solid; }
@media print {
  /* Rahmen von index.php ausblenden und die ganze Seite drucken */
  .header { display: none; }
  .content { height: auto; overflow: visible; margin: 0; }
}
</style>
<div class="wetter">
<h1>Wetter <?= ORT ?></h1>
<?php if ($abrufen): ?><div class="warten" id="warten" role="status"><span class="kreis"></span><span id="meldung">Bitte warten, Wetterdaten werden abgerufen …</span></div><?php endif; ?>
<nav aria-label="Zeitraum">
  <?php foreach (['tag' => 'Tag', 'woche' => 'Woche', 'monat' => 'Monat', 'jahr' => 'Jahr', 'vorhersage' => 'Vorhersage'] as $k => $name): ?>
    <a href="<?= $link($k, $tag) ?>"<?= $k === $ansicht ? ' aria-current="page"' : '' ?>><?= $name ?></a>
  <?php endforeach; ?>
</nav>
<?php if ($ansicht !== 'vorhersage'): ?><nav aria-label="Datum">
  <?php if ($von > strtotime(START)): ?><a href="<?= $link($ansicht, max(START, $erster->modify("-$schritt")->format('Y-m-d'))) ?>" aria-label="Zurück">&lt;&lt;</a><?php endif; ?>
  <form method="get">
    <?php if ($eingebettet): ?><input type="hidden" name="tab" value="<?= htmlspecialchars($tabname) ?>"><?php endif; ?>
    <input type="hidden" name="ansicht" value="<?= $ansicht ?>">
    <input type="date" name="tag" aria-label="Datum wählen" value="<?= $tag ?>" min="<?= START ?>" max="<?= $max ?>">
    <button>OK</button>
  </form>
  <?php if (date('Y-m-d', $bis) <= $max): ?><a href="<?= $link($ansicht, date('Y-m-d', $bis)) ?>" aria-label="Weiter">&gt;&gt;</a><?php endif; ?>
  <a href="<?= $link($ansicht, date('Y-m-d')) ?>">Heute</a>
</nav><?php endif; ?>
<h2><?= $titel ?></h2>
<?php if (!$rows): ?><p>Für diesen Zeitraum ist noch nichts gespeichert.</p><?php else: ?>
<p>Luft <?= $zahl($gesamt['tmin']) ?> bis <?= $zahl($gesamt['tmax']) ?> °C (Mittel <?= $zahl($gesamt['tmittel']) ?> °C), Niederschlag <?= $beide($gesamt, 'regen', ' mm') ?>, Sonne <?= $beide($gesamt, 'sonne', ' h') ?>, stärkste Böe <?= $zahl($gesamt['boe']) ?> km/h.</p>
<?php if ($st): ?>
<section class="tabelle statistik">
<details>
<summary><?= $ansicht === 'jahr' ? 'Jahresstatistik' : 'Monatsstatistik' ?></summary>
<p><?= ORT ?>, <?= $titel ?>. Messwerte für <?= $st['tage'] ?> von <?= $anzahl ?> Tagen<?= $anzahl < $voll ? ', Zeitraum noch nicht vollständig' : '' ?>.</p>
<table>
<tr class="kopf"><th>Temperatur (°C)</th><td>Wert</td><td>Datum</td><td>Ø <?= substr(VERGLEICH_VON, 2) ?>–<?= substr(VERGLEICH_BIS, 2) ?></td><td colspan="2">Abweichung</td></tr>
<?php
$zeile('Ø', $st['tmittel'], '°C', '', $reihe['tmittel']);
$zeile('Maximum', $st['tmax'], '°C', (string) $st['tmaxtag']);
$zeile('Minimum', $st['tmin'], '°C', (string) $st['tmintag']);
$zeile('Sommertage (Tmax ≥ 25)', $st['sommer'], '');
$zeile('Heiße Tage (Tmax ≥ 30)', $st['heiss'], '');
$zeile('Vegetationst. (Tmittel ≥ 5)', $st['vegetation'], '');
$zeile('Frosttage (Tmin ≤ 0)', $st['frost'], '');
$zeile('Eistage (Tmax ≤ 0)', $st['eis'], '');
?>
<tr class="kopf"><th>Niederschlag (mm)</th><td colspan="5"></td></tr>
<?php
$zeile('Summe', $st['regen'], 'mm', '', $reihe['regen'], true);
$zeile('Größte Tagessumme', $st['rmax'], 'mm', (string) $st['rmaxtag']);
if ($ansicht === 'monat') $zeile('Summe seit Jahresbeginn', $seit['regen'], 'mm', '', $reihe['seit'], true);
$zeile('Regentage (≥ 0,1)', $st['regentage'], '');
?>
<tr class="kopf"><th>Sonnenscheindauer (h)</th><td colspan="5"></td></tr>
<?php $zeile('Summe', $st['sonne'], 'h', '', $reihe['sonne'], true); ?>
</table>
<p><small>Mittel aus den Jahren <?= VERGLEICH_VON ?> bis <?= VERGLEICH_BIS ?> aus Open-Meteo-Modelldaten, kein amtliches Klimamittel. Extremwerte aus Stundenwerten. Alle Angaben ohne Gewähr.</small></p>
<button type="button" onclick="print()">Drucken / als PDF speichern</button>
</details>
<script>
// Die Statistik bleibt beim Blättern so auf- oder zugeklappt wie zuletzt
(statistik => {
  try { statistik.open = sessionStorage.getItem('wetterStatistik') === 'offen'; } catch {}
  statistik.addEventListener('toggle', () => {
    try { sessionStorage.setItem('wetterStatistik', statistik.open ? 'offen' : 'zu'); } catch {}
  });
})(document.currentScript.previousElementSibling);
</script>
</section>
<?php endif; ?>
<div class="raster">
<?php foreach (['temp', 'regen', 'wind', 'druck', 'feuchte', 'sonne'] as $id): ?><div class="box"><canvas id="<?= $id ?>"></canvas></div><?php endforeach; ?>
</div>
<?php endif; ?>
<?php if ($tage): ?>
<div class="tabelle"><details>
<summary><?= $ansicht === 'jahr' ? 'Monatstabelle' : 'Tagestabelle' ?></summary>
<div class="tabelle"><table>
<tr><th><?= $ansicht === 'jahr' ? 'Monat' : 'Tag' ?></th><th>Min °C</th><th>Mittel °C</th><th>Max °C</th><th>Regen mm</th><th>Sonne h</th><th>Böe km/h</th></tr>
<?php foreach ($tage as $t => $z): ?>
<?php if ($ansicht === 'jahr'):
    $name = $monate[date('n', strtotime($t)) - 1];
    $ziel = $link('monat', $t . '-01');
    $hinweis = $z['stunden'] < 24 * date('t', strtotime($t)) - 24 ? ' (unvollständig)' : '';
else:
    $name = date('d.m.', strtotime($t));
    $ziel = $link('tag', $t);
    $hinweis = ($z['prognose'] ? ' (mit Vorhersage)' : '') . ($z['stunden'] < 23 ? ' (unvollständig)' : '');
endif; ?>
<tr><th><a href="<?= $ziel ?>"><?= $name ?></a><?= $hinweis ?></th>
<?php foreach (['tmin', 'tmittel', 'tmax', 'regen', 'sonne', 'boe'] as $k): ?><td><?= $zahl($z[$k]) ?></td><?php endforeach; ?></tr>
<?php endforeach; ?>
<tr class="summe"><th>Gesamt</th>
<?php foreach (['tmin', 'tmittel', 'tmax', 'regen', 'sonne', 'boe'] as $k): ?><td><?= $beide($gesamt, $k) ?></td><?php endforeach; ?></tr>
</table>
<p><small>Gesamt: Regen und Sonne als Summe (bei Vorhersageanteil: gemessen, in Klammer mit Vorhersage), Temperatur als Minimum, Mittel und Maximum, Böe als Höchstwert.</small></p></div>
</details></div>
<?php endif; ?>
<footer>
<p>Modelldaten (keine Stationsmessung): <a href="https://open-meteo.com/">Weather data by Open-Meteo.com</a> (CC BY 4.0).</p>
  <button type="button" id="loeschen" onclick="document.getElementById('abfrage').showModal()"<?= $abrufen ? ' disabled' : '' ?>>DB löschen</button>
</footer>
<dialog id="abfrage">
  <form method="post" action="<?= basename(__FILE__) ?>">
    <input type="hidden" name="tab" value="<?= htmlspecialchars($tabname) ?>">
    <p>Alle gespeicherten Wetterdaten wirklich löschen?<br>Danach werden sie neu ab <?= substr(START, 0, 4) ?> abgerufen.</p>
    <?php if ($text('kennwort') === 'falsch'): ?><p role="alert"><strong>Kennwort falsch.</strong></p><?php endif; ?>
    <p><label>Kennwort: <input type="password" name="kennwort" required autofocus></label></p>
    <button name="db_loeschen" value="1">Löschen</button>
    <button type="button" onclick="this.closest('dialog').close()">Abbrechen</button>
  </form>
</dialog>
<div class="warten" id="laden" role="status" hidden><span class="kreis"></span>Bitte warten, Daten werden geladen …</div>
<script>
// Hinweis, wenn ein Seitenwechsel länger als 0,7 Sekunden dauert
let ladeUhr;
function ladehinweis() {
  clearTimeout(ladeUhr);
  ladeUhr = setTimeout(() => document.getElementById('laden').hidden = false, 700);
}
document.addEventListener('click', e => {
  if (e.target.closest('a[href^="?"]') && !e.ctrlKey && !e.metaKey && !e.shiftKey) ladehinweis();
});
document.addEventListener('submit', e => { if (!e.defaultPrevented) ladehinweis(); });
// Beim Zurückblättern im Browser den Hinweis wieder ausblenden
addEventListener('pageshow', () => { clearTimeout(ladeUhr); document.getElementById('laden').hidden = true; });
</script>
<script src="chart.js"></script>
<script>
const d = <?= json_encode($punkte, JSON_HEX_TAG) ?>;
const proTag = <?= $ansicht === 'tag' ? 'false' : 'true' ?>;
// Werte an die Datenpunkte schreiben; was sich überlappen würde, wird ausgelassen
const beschriftung = {
  id: 'beschriftung',
  afterDatasetsDraw(chart) {
    const ctx = chart.ctx, belegt = [];
    ctx.save();
    ctx.font = '11px system-ui, sans-serif';
    ctx.fillStyle = getComputedStyle(document.body).color;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'bottom';
    chart.data.datasets.forEach((reihe, i) => {
      if (!chart.isDatasetVisible(i)) return;
      chart.getDatasetMeta(i).data.forEach((punkt, j) => {
        const wert = reihe.data[j];
        if ((chart.config.type === 'line' && j % 2) || wert === null || (chart.config.type === 'bar' && wert === 0)) return;
        const text = wert.toLocaleString('de-DE', {maximumFractionDigits: 1});
        const b = ctx.measureText(text).width + 4;
        const x = punkt.x, y = punkt.y - 4;
        if (belegt.some(r => Math.abs(r.x - x) < (r.b + b) / 2 && Math.abs(r.y - y) < 12)) return;
        belegt.push({x, y, b});
        ctx.fillText(text, x, y);
      });
    });
    ctx.restore();
  }
};
// Temperaturlinien unter 0 °C blau; der Farbverlauf wechselt genau an der Nulllinie
const MINUSBLAU = {tmin: '#0d3b8c', tmittel: '#6fb1ee', tmax: '#1e6fd9', luft: '#1e6fd9'};
function frostfarben(farbe, blau) {
  const punkt = c => c.raw < 0 ? blau : farbe;
  return {pointBackgroundColor: punkt, pointBorderColor: punkt, borderColor: c => {
    const flaeche = c.chart.chartArea;
    if (!flaeche) return farbe;
    const null_ = (c.chart.scales.y.getPixelForValue(0) - flaeche.top) / (flaeche.bottom - flaeche.top);
    const p = Math.min(1, Math.max(0, null_));
    const verlauf = c.chart.ctx.createLinearGradient(0, flaeche.top, 0, flaeche.bottom);
    [[0, farbe], [p, farbe], [p, blau], [1, blau]].forEach(([stelle, f]) => verlauf.addColorStop(stelle, f));
    return verlauf;
  }};
}
// Windrichtung: Pfeile zwischen Diagramm und Zeitangaben zeigen, wohin der Wind weht
const HIMMEL = ['N', 'NO', 'O', 'SO', 'S', 'SW', 'W', 'NW'];
const himmel = grad => HIMMEL[Math.round(grad / 45) % 8];
const gradVon = z => z.richtung ?? z.p_richtung ?? null;
const windpfeile = {
  id: 'windpfeile',
  afterDatasetsDraw(chart) {
    const ctx = chart.ctx, y = chart.chartArea.bottom + 11;
    let letzte = -Infinity;
    ctx.save();
    ctx.strokeStyle = '#171c1f';
    ctx.lineWidth = 1.5;
    chart.getDatasetMeta(0).data.forEach((_, j) => {
      const x = chart.scales.x.getPixelForValue(j), grad = gradVon(d[j]);
      if (grad === null || x - letzte < 18) return;
      letzte = x;
      ctx.save();
      ctx.translate(x, y);
      ctx.rotate((grad + 180) * Math.PI / 180);
      ctx.beginPath();
      ctx.moveTo(0, 7); ctx.lineTo(0, -7);
      ctx.moveTo(-4, -2); ctx.lineTo(0, -7); ctx.lineTo(4, -2);
      ctx.stroke();
      ctx.restore();
    });
    ctx.restore();
  }
};
function zeichne(id, titel, reihen, type = 'line') {
  if (!d.length) return;
  new Chart(document.getElementById(id), {type, plugins: id === 'wind' ? [beschriftung, windpfeile] : [beschriftung], data: {labels: d.map(z => z.label),
    datasets: reihen.flatMap(([label, feld, farbe]) => ['', 'p_']
      .filter(vor => !vor || d.some(z => z[vor + feld] != null))
      .map(vor => ({label: vor ? label + ' (Vorhersage)' : label, data: d.map(z => z[vor + feld] ?? null),
        borderColor: farbe, backgroundColor: vor ? farbe + '66' : farbe, borderDash: vor ? [6, 4] : [], pointRadius: proTag ? 3 : 0,
        // Tageswerte mit Vorhersageanteil: Linie strichliert, Balken heller mit Rand
        segment: {borderDash: c => vor || d[c.p1DataIndex].prognose ? [6, 4] : undefined},
        ...(id === 'temp' ? frostfarben(farbe, MINUSBLAU[feld]) : {}),
        ...(type === 'bar' ? {borderWidth: 1, backgroundColor: d.map(z => vor || z.prognose ? farbe + '55' : farbe)} : {})})))},
    options: {maintainAspectRatio: false, animation: false, layout: {padding: {right: 12}}, interaction: {mode: 'index', intersect: false},
      plugins: {title: {display: true, text: titel, padding: 10},
        tooltip: {callbacks: {footer: punkte => id === 'wind' && gradVon(d[punkte[0].dataIndex]) !== null ? 'Wind aus ' + himmel(gradVon(d[punkte[0].dataIndex])) : ''}}}, scales: {x: {ticks: {maxTicksLimit: 12, maxRotation: 0, padding: id === 'wind' || id === 'druck' ? 22 : 3}}, y: {grace: '12%'}}}});
}
const g = <?= json_encode($gesamt) ?>;
// Diagrammtitel mit zweiter Zeile für Minimum, Durchschnitt und Maximum
function minmax(titel, min, mittel, max) {
  const z = v => v == null ? '–' : v.toLocaleString('de-DE', {maximumFractionDigits: 1});
  return [titel, 'Min ' + z(g[min]) + '   Ø ' + z(g[mittel]) + '   Max ' + z(g[max])];
}
zeichne('temp', minmax('Temperatur (°C)', 'tmin', 'tmittel', 'tmax'), proTag ? [['Min', 'tmin', '#3b7dc4'], ['Mittel', 'tmittel', '#8a8f95'], ['Max', 'tmax', '#d1603d']] : [['Luft', 'luft', '#d1603d']]);
// Summe: Messwerte, bei Vorhersageanteil dahinter in Klammer die Summe aus beiden
function summe(feld, einheit = '') {
  if (g[feld] == null) return '';
  const z = v => v == null ? '–' : v.toLocaleString('de-DE', {minimumFractionDigits: 1, maximumFractionDigits: 1}) + (einheit && ' ' + einheit);
  return 'Summe ' + (g['e_' + feld] != null ? z(g['e_' + feld]) + ' (' + z(g[feld]) + ')' : z(g[feld]));
}
zeichne('regen', ['Niederschlag (mm)', summe('regen')], [['Niederschlag', 'regen', '#3b7dc4']], 'bar');
zeichne('wind', minmax('Wind (km/h)', 'wmin', 'wind', 'wmax'), [['Mittelwind', 'wind', '#3f8f85'], ['Böen', 'boe', '#e0a100']]);
zeichne('druck', minmax('Luftdruck auf Meereshöhe (hPa)', 'dmin', 'druck', 'dmax'), [['Druck', 'druck', '#8a6fb0']]);
zeichne('feuchte', minmax('Luftfeuchtigkeit (%)', 'fmin', 'feuchte', 'fmax'), [['Feuchte', 'feuchte', '#3f8f85']]);
zeichne('sonne', [proTag ? 'Sonnenschein (Stunden)' : 'Sonnenschein (Minuten je Stunde)', summe('sonne', proTag ? '' : 'h')], [['Sonne', 'sonne', '#e0a100']], 'bar');

async function abrufen() {
  const meldung = document.getElementById('meldung');
  try {
    for (;;) {
      const antwort = await fetch('<?= basename(__FILE__) ?>?sync=1', {cache: 'no-store'});
      const s = await antwort.json();
      if (s.fehler) throw new Error(s.fehler);
      if (s.fertig) break;
      meldung.textContent = 'Bitte warten, Wetterdaten sind bis ' + s.bisher + ' gespeichert …';
    }
    // Neu laden ohne erneutes Absenden des Tab-Formulars
    location.replace(<?= json_encode(str_replace('&amp;', '&', $link($ansicht, $tag))) ?>);
  } catch (e) {
    document.getElementById('warten').classList.add('aus');
    document.getElementById('loeschen').disabled = false;
    meldung.textContent = 'Der Abruf ist fehlgeschlagen (' + e.message + '). Angezeigt wird der gespeicherte Stand. Lade die Seite neu, um es noch einmal zu versuchen.';
  }
}
if (document.getElementById('warten')) abrufen();
<?php if ($text('kennwort') === 'falsch'): ?>document.getElementById('abfrage').showModal();<?php endif; ?>
</script>
</div>
<?php if (!$eingebettet): ?>
</body>
</html>
<?php endif; ?>
