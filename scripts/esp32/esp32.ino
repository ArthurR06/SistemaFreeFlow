#include <WiFi.h>
#include <HTTPClient.h>
#include <SPI.h>
#include <MFRC522.h>
#include <time.h>
#include <sys/time.h>
#include <WiFiClient.h>
#include <WiFiClientSecure.h>
#include "secrets.h"

// ==========================================
// WI-FI
// ==========================================

const char* ssid = WIFI_SSID;
const char* password = WIFI_PASSWORD;

// ==========================================
// SERVIDOR FASTAPI
// ==========================================

// Endpoint HTTPS publicado na Vercel
const char* URL_EVENTO = FREEFLOW_API_URL;

// ==========================================
// MAC DOS DOIS ESP32
// ==========================================

// ESP32 antigo = Faixa 1
const char* MAC_FAIXA_1 =
  "8C:94:DF:4C:E9:B4";

// ESP32 novo = Faixa 2
const char* MAC_FAIXA_2 =
  "20:9B:A9:8B:91:74";

// ==========================================
// RFID RC522
// ==========================================

#define SS_PIN 5
#define RST_PIN 2

#define SCK_PIN 18
#define MISO_PIN 19
#define MOSI_PIN 23

MFRC522 rfid(SS_PIN, RST_PIN);

// ==========================================
// CONFIGURAÇÃO DA FAIXA
// ==========================================

int faixa = 0;

String sensorId = "";

String origem = "esp32_rfid";

// Evita múltiplas leituras locais
// da mesma tag em sequência
String ultimaTag = "";

unsigned long ultimoEnvio = 0;

const unsigned long intervaloEntreLeituras = 3000;


// ==========================================
// IDENTIFICA A FAIXA PELO MAC DO ESP32
// ==========================================

void identificarFaixa() {

  WiFi.mode(WIFI_STA);

  delay(200);

  String mac = WiFi.macAddress();

  mac.toUpperCase();

  Serial.println("");
  Serial.println("==============================");

  Serial.print("MAC deste ESP32: ");
  Serial.println(mac);

  if (mac == MAC_FAIXA_1) {

    faixa = 1;
    sensorId = "rfid_faixa_1";

  }

  else if (mac == MAC_FAIXA_2) {

    faixa = 2;
    sensorId = "rfid_faixa_2";

  }

  else {

    faixa = 0;
    sensorId = "esp32_nao_cadastrado";

  }

  Serial.print("Faixa identificada: ");
  Serial.println(faixa);

  Serial.print("Sensor: ");
  Serial.println(sensorId);

  Serial.println("==============================");
}


// ==========================================
// DATA / HORA
// ==========================================

String pegarTimestamp() {

  // Usa o relógio sincronizado por NTP em UTC e preserva milissegundos.
  struct timeval agora;
  if (gettimeofday(&agora, nullptr) != 0 || agora.tv_sec < 1700000000) {
    Serial.println(
      "ERRO: horario NTP indisponivel. Evento nao enviado."
    );
    return "";
  }

  struct tm timeinfo;
  if (gmtime_r(&agora.tv_sec, &timeinfo) == nullptr) {
    Serial.println("ERRO: nao foi possivel converter o horario UTC.");
    return "";
  }

  char base[24];
  strftime(
    base,
    sizeof(base),
    "%Y-%m-%dT%H:%M:%S",
    &timeinfo
  );

  char buffer[40];
  snprintf(
    buffer,
    sizeof(buffer),
    "%s.%03ldZ",
    base,
    static_cast<long>(agora.tv_usec / 1000)
  );

  return String(buffer);
}

// ==========================================
// CONVERTE UID RFID PARA STRING
// ==========================================

String lerUID() {

  String uid = "";

  for (
    byte i = 0;
    i < rfid.uid.size;
    i++
  ) {

    if (
      rfid.uid.uidByte[i] < 0x10
    ) {

      uid += "0";

    }

    uid += String(
      rfid.uid.uidByte[i],
      HEX
    );
  }

  uid.toUpperCase();

  return uid;
}


// ==========================================
// CONECTA AO WI-FI
// ==========================================

void conectarWiFi() {

  Serial.println("");
  Serial.println("Conectando ao Wi-Fi...");

  WiFi.begin(
    ssid,
    password
  );

  while (
    WiFi.status() != WL_CONNECTED
  ) {

    delay(500);
    Serial.print(".");
  }

  Serial.println("");

  Serial.println(
    "Wi-Fi conectado!"
  );

  Serial.print(
    "IP deste ESP32: "
  );

  Serial.println(
    WiFi.localIP()
  );
}


// ==========================================
// ENVIA EVENTO PARA O FASTAPI
// ==========================================

void enviarEvento(String uid, String timestamp, unsigned long instanteCapturaMicros) {

  if (
    WiFi.status() != WL_CONNECTED
  ) {

    Serial.println(
      "Wi-Fi desconectado!"
    );

    return;
  }

  if (faixa == 0) {

    Serial.println(
      "ERRO: ESP32 nao cadastrado."
    );

    return;
  }


  WiFiClient clientHttp;
  WiFiClientSecure clientHttps;

  HTTPClient http;

  // Considera o tempo de inicialização de uma função na nuvem.
  http.setConnectTimeout(15000);
  http.setTimeout(15000);


  if (timestamp.length() == 0) {
    Serial.println("Passagem cancelada: horario NTP indisponivel.");
    return;
  }

  String json = "{";

  json += "\"id_veiculo\":\"";
  json += uid;
  json += "\",";

  json += "\"faixa\":";
  json += String(faixa);
  json += ",";

  json += "\"timestamp_evento\":\"";
  json += timestamp;
  json += "\",";

  json += "\"sensor_id\":\"";
  json += sensorId;
  json += "\",";

  json += "\"origem\":\"";
  json += origem;
  json += "\"";

  json += "}";


  Serial.println("");
  Serial.println("==============================");
  Serial.println("NOVA PASSAGEM");
  Serial.println("==============================");

  Serial.print("Faixa: ");
  Serial.println(faixa);

  Serial.print("Sensor: ");
  Serial.println(sensorId);

  Serial.print("UID: ");
  Serial.println(uid);

  Serial.print("Horario: ");
  Serial.println(timestamp);

  Serial.print("CAPTURA_UTC: ");
  Serial.println(timestamp);

  Serial.println("");

  Serial.println(
    "Enviando para API FreeFlow..."
  );


  bool conexaoIniciada = false;

  if (String(URL_EVENTO).startsWith("https://")) {

    // Para o MVP acadêmico, aceita o certificado HTTPS
    // apresentado pela Vercel sem armazenar uma CA no ESP32.
    clientHttps.setInsecure();

    conexaoIniciada = http.begin(
      clientHttps,
      URL_EVENTO
    );

  }

  else {

    conexaoIniciada = http.begin(
      clientHttp,
      URL_EVENTO
    );

  }


  if (!conexaoIniciada) {

    Serial.println(
      "ERRO: nao foi possivel iniciar a conexao HTTP."
    );

    return;
  }


  http.addHeader(
    "Content-Type",
    "application/json"
  );

  http.addHeader(
    "X-API-Key",
    FREEFLOW_API_KEY
  );


  unsigned long inicioPostMicros = micros();
  int codigoResposta =
    http.POST(json);
  unsigned long duracaoPostMicros = micros() - inicioPostMicros;
  unsigned long capturaAteRespostaMicros = micros() - instanteCapturaMicros;

  Serial.printf(
    "LATENCIA_POST_MS=%.3f\\n",
    duracaoPostMicros / 1000.0
  );
  Serial.printf(
    "LATENCIA_CAPTURA_ATE_RESPOSTA_MS=%.3f\\n",
    capturaAteRespostaMicros / 1000.0
  );

  Serial.print("HTTP: ");
  Serial.println(codigoResposta);


  if (
    codigoResposta > 0
  ) {

    Serial.println("");

    Serial.println(
      "Resposta do FastAPI:"
    );

    Serial.println(
      http.getString()
    );

  }

  else {

    Serial.println("");

    Serial.print(
      "ERRO HTTP: "
    );

    Serial.println(
      http.errorToString(
        codigoResposta
      )
    );

  }


  http.end();

  Serial.println("==============================");
}


// ==========================================
// SETUP
// ==========================================

void setup() {

  Serial.begin(115200);

  delay(1500);


  // ========================================
  // IDENTIFICA ESP32
  // ========================================

  identificarFaixa();


  Serial.println("");
  Serial.println("==============================");
  Serial.println("       SISTEMA FREEFLOW");
  Serial.println("==============================");


  // ========================================
  // INICIALIZA SPI + RFID
  // ========================================

  SPI.begin(
    SCK_PIN,
    MISO_PIN,
    MOSI_PIN,
    SS_PIN
  );


  rfid.PCD_Init();


  delay(100);


  Serial.println("");

  Serial.println(
    "RFID RC522 inicializado."
  );

  Serial.println(
    "Versao do leitor:"
  );

  rfid.PCD_DumpVersionToSerial();


  // ========================================
  // WI-FI
  // ========================================

  conectarWiFi();


  // ========================================
  // UTC: os timestamps enviados à API são armazenados em UTC.
  // ========================================

  configTime(
    0,
    0,
    "pool.ntp.org",
    "time.nist.gov"
  );


  delay(1000);


  Serial.println("");
  Serial.println("==============================");


  if (faixa == 1) {

    Serial.println(
      "FAIXA 1 PRONTA"
    );

  }

  else if (faixa == 2) {

    Serial.println(
      "FAIXA 2 PRONTA"
    );

  }

  else {

    Serial.println(
      "ESP32 NAO CADASTRADO!"
    );

  }


  Serial.println(
    "Aproxime uma tag RFID."
  );

  Serial.println("==============================");
}


// ==========================================
// LOOP PRINCIPAL
// ==========================================

void loop() {

  // ========================================
  // RECONECTA WI-FI
  // ========================================

  if (
    WiFi.status() != WL_CONNECTED
  ) {

    Serial.println(
      "Wi-Fi caiu. Reconectando..."
    );

    WiFi.disconnect();

    conectarWiFi();

  }


  // ========================================
  // PROCURA TAG RFID
  // ========================================

  if (
    !rfid.PICC_IsNewCardPresent()
  ) {

    delay(20);

    return;
  }


  if (
    !rfid.PICC_ReadCardSerial()
  ) {

    delay(20);

    return;
  }


  String uidLido =
    lerUID();

  // Marca a captura após a leitura completa do UID RFID.
  unsigned long instanteCapturaMicros = micros();
  String timestampCaptura = pegarTimestamp();
  if (timestampCaptura.length() == 0) {
    rfid.PICC_HaltA();
    rfid.PCD_StopCrypto1();
    delay(20);
    return;
  }

  unsigned long agora =
    millis();


  Serial.println("");

  Serial.print(
    "Tag detectada na FAIXA "
  );

  Serial.print(
    faixa
  );

  Serial.print(
    ": "
  );

  Serial.println(
    uidLido
  );


  // ========================================
  // EVITA REPETIÇÃO LOCAL MUITO RÁPIDA
  // ========================================

  if (
    uidLido == ultimaTag &&
    agora - ultimoEnvio <
      intervaloEntreLeituras
  ) {

    Serial.println(
      "Leitura repetida local ignorada."
    );


    rfid.PICC_HaltA();

    rfid.PCD_StopCrypto1();

    return;
  }


  ultimaTag =
    uidLido;


  ultimoEnvio =
    agora;


  // ========================================
  // ENVIA PARA O BACKEND
  // ========================================

  enviarEvento(
    uidLido,
    timestampCaptura,
    instanteCapturaMicros
  );


  // ========================================
  // FINALIZA RFID
  // ========================================

  rfid.PICC_HaltA();

  rfid.PCD_StopCrypto1();


  delay(20);
}
