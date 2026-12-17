// Local MQTT broker. Listens on this computer only.
import { createServer } from 'node:net'
import { Aedes } from 'aedes'

const port = Number(process.env.MQTT_PORT ?? 1883)
const host = '127.0.0.1'
const broker = await Aedes.createBroker()
const server = createServer(broker.handle)

server.on('error', (error) => {
  console.error(`broker failed: ${error.message}`)
  process.exit(1)
})
server.listen(port, host, () => console.log(`broker ready on ${host}:${port}`))
broker.on('clientReady', (client) => console.log(`connected: ${client.id}`))
broker.on('clientDisconnect', (client) => console.log(`left: ${client.id}`))
